# Plex

**[User guide](../user-guide.md)** · Previous: [Tools](tools.md) · Next: [Diagnostics and maintenance](diagnostics-and-maintenance.md)

Plex integration is optional and off by default. When it is on, BeatNeat keeps your Plex
server in step with the files it writes and repairs what Plex itself files wrongly (artists,
albums, posters, playlists). It never changes a media file during a Plex sync and never changes
Plex's library-wide preferences.

For Jellyfin, Emby, Navidrome and Lidarr, see [Other media servers](media-servers.md).

## The Playlists page

**Tools > Plex and players > Playlists** puts a playlist in a better order. It takes playlists in Plex and
playlist files in your music folders. Your music files are never changed.

You can rearrange M3U and M3U8 files in place. For a PLS or XSPF file with one local path
per song, choose **Save as M3U8**. The original stays as it is. Titles and player options
from the original format do not carry over. Use **Check for new playlists in Settings**
beside **Read again** to find files added since the last check.

If Plex stops while changing a playlist, look on Home or Arrange. The message names the
copy when one was made. Choose **Continue** to finish or **Put the old order back**.
Leave the copy in Plex until the change has finished.

1. **Pick.** Tick one or more playlists and choose **Arrange playlist**. Enter or a double-click on a
   row opens that one. **Good to know** says why a playlist can't be changed.
2. **Turn on what you want**, one switch or all three:

   | Switch | What it does |
   |---|---|
   | **Remove repeats** | The same song again leaves. The first one stays. |
   | **Shuffle** | A random order. It stays the same until you choose **Shuffle again**. |
   | **Spread** | Keeps songs by one artist apart. You can also spread by album, genre, decade or mood. The slider goes from **Keep my order** to **As far as possible**. |

3. **Look.** The picture shows the order now and after. The numbers under it say how many songs
   get a different number and how often one artist comes twice in a row.
4. **Keep a song where it is.** Tick **Keep here** beside it. It holds its number through repeat
   removal, Shuffle and Spread. If the shorter playlist no longer has that number, the page names
   the song and shows its new number before you make the change.
5. **Change playlist…** asks once and names the repeats that leave. Nothing changes before you say
   yes. If the playlist changed in the meantime, nothing is written.
6. **Undo…** puts the old order back. It works as long as nobody changes the playlist in between.

**What else helps:**

- **Several playlists:** each one is arranged by itself. Songs never move between them.
- **Another version of a song** is not a repeat. Only the same song leaves by itself.
- **Parts of a recording** can have their own titles and start and stop times. The page shows
  the times in seconds. Different playback options keep two parts of the same file separate.
  Changing the order moves each part with its instructions.
- **Plex** uses its own song number when an item has several files. BeatNeat won't choose a file
  for you or call another item a repeat just because it shares one of those files.
- **Spread at 70 %** aims for 70 % of the biggest gap possible without locks, rounded to the
  nearest whole song with halves rounded up. It aims for at least one song between when possible
  and keeps a bigger gap if you already have one.
- **More than half** can still work. Three songs by one artist and two by others can alternate.
  Two songs by that artist must sit together only if the artist has at least two more songs than
  all the others combined, or if locked positions force it.
- **Locked songs and guests** can leave less room. Spread tries to separate the main artists as
  far as the locks allow, then tries to separate guests without bringing the main artists closer.
  It can miss a better order. The page shows the gap it found for the main artists.
- **Songs BeatNeat doesn't know:** the page counts them. They are not kept apart.
- **Playlist files:** the page says when BeatNeat last looked for them. **Check for new playlists
  now** in **Settings > Tags and names > File and folder names** finds newer ones.

### When the page offers a copy instead

**Save as a new playlist…** leaves your playlist alone and makes an ordinary one in the new order.
For these two, it is the only way:

- **A smart playlist:** Plex fills it by its own rules.
- **A playlist that a saved rule fills:** the next update of the rule would undo your order. You can
  also change the order in the rule, under **Build**.

**Adding songs by hand or from the Inbox**

The automation tools can add songs to one playlist at a time. Choose a regular Plex playlist,
or one in Emby or Jellyfin. Save the playlist user ID with the server address in Settings.
JRiver needs a playlist you have already made and a version that supports playlist changes.
For Kodi, Navidrome or a folder, choose an M3U8 file BeatNeat wrote. You can also give a new
playlist a name, except in JRiver. A copy that BeatNeat renews every night takes no songs, because
another change would end its renewal.

The preview counts songs to add, songs already there and songs the program cannot find.
Only the first group goes to the end, in the order you chose. Confirm once. Your music files
stay as they are. Navidrome shows the change after it scans the folder.

**Activity** has one row for each addition, also when one click fills several playlists. It says
how many songs went to which playlist and how many stayed out. Open the row to see each song.

**Undo** on that row looks at each playlist first and then asks once. Plex, Emby and Jellyfin give
each entry its own number. Undo uses those numbers and leaves entries other people added in place.
A song that somebody moved or removed in the playlist stays as it is, and BeatNeat names it. A file
or JRiver playlist must still match the saved result. If it changed, BeatNeat stops. A new server
playlist stays in the program when Undo takes the songs out.

If a program is off, its songs stay and you can undo them later. If JRiver stops in the middle of an
Undo, songs can be missing from the playlist. Activity says so and offers **Undo** again, which
brings them back.

### A playlist as a file, or in another program

Open a playlist and look in **More**:

- **Save as a file…** writes M3U8, M3U, PLS, XSPF or CSV.
- **Copy to another program…** takes it to Kodi, Navidrome or JRiver.
  [Set the program up](media-servers.md) first.

| Program | What BeatNeat does there |
|---|---|
| **Kodi** | Writes a playlist file to the device's playlist folder. |
| **Navidrome** | Writes a playlist file to the music folder. Navidrome shows it after its next scan. |
| **JRiver** | Fills a playlist that is already there and empty. Make it in JRiver first, with the name of the copy. |

Both ask whether to use the new order or the order as it is now. They name every song that can't go
along, with the reason. A file does not follow later changes, so save it again after one.
BeatNeat can [renew a copy every night](#renew-a-copy-every-night).

BeatNeat replaces only a copy that it made itself from the same playlist, and only if nobody
changed it since. It never changes a Smartlist in JRiver. **Undo** gives the old copy back, or takes
a new one away.

If you replace an existing file, BeatNeat saves and checks a copy first. Choose **Undo** in
**Playlists > History** to restore it. If another program has changed the file, Undo leaves it alone.
Save exports outside the recovery folder. You can save a playlist beside that folder.
The old file can be larger than 8 MB. If the new file is larger than 8 MB, choose a new
name because History cannot record a replacement of that size for Undo.
If the recovery copy is missing or has changed, History explains why Undo is unavailable.
After you reconnect a missing drive, open History again.

When exporting or copying, BeatNeat checks for files on this computer. It treats network
shares as unavailable without contacting them. Choose
**Leave out** or **Keep the line** for missing files. The count describes paths in the
copy. It cannot tell you whether the other player can play them.

Choose **M3U8** for most players. **M3U** is for older players that read Windows-1252. A player
that ignores the file's encoding can show different letters or miss a song. The preview names
paths that are too long to read back, songs M3U can't include and titles that lose letters.

M3U8 and M3U files keep the titles and numeric VLC start and stop times. Choose a player that
understands those times. Other playback options stay in the original playlist. PLS, XSPF, CSV
and copies for other programs lose the times. The preview names the entries that would play
the whole recording.

For a table in Excel, use **Data > From Text/CSV**, select **UTF-8** and choose **Comma** as the
delimiter. Import the columns as text. BeatNeat quotes each field and guards a formula at the
start of a cell. A semicolon inside a title belongs to the title.

### Renew a copy every night

**Copies** at the top of the page lists the copies in Kodi, Navidrome and JRiver. Choose one and tick
**Renew this copy every night**. It is off at first.

- **When:** in the overnight hours of **Settings > Audio and formats > Analysis**, like the nightly
  check of Plex. BeatNeat or its server must be running then. The page shows the last time and the
  next one.
- **What:** if the playlist changed, BeatNeat writes the copy again. Each renewal is in
  [Activity](activity-undo-and-recovery.md) with its Undo. After an Undo, the copy waits until the
  playlist changes again.
- **If somebody changed the copy** in the other program, or took it away, BeatNeat leaves it alone.
- **If something is missing,** the old copy stays. For example, the playlist is empty, a drive is off
  or the other program doesn't answer. BeatNeat tries up to three times a night.
- **If songs can't be found,** the old copy stays too, and the page names them. A night takes a song
  out of the copy only when you took it out of the playlist.

After a **Rename**, the other programs learn the new file names later than BeatNeat. The next try
after that renews the copy.

- **A playlist in Plex:** Plex takes renamed, converted and removed files out of its playlists, and
  BeatNeat [puts the songs back](#playlists-when-files-move). The copy waits until that is done. Sync
  with Plex to have it sooner.
- **A playlist file** needs nothing from Plex.
- **A copy in JRiver:** send JRiver the waiting changes.

You can copy the playlist yourself at any time. If BeatNeat is still putting a song back in Plex,
the preview warns you. Copying now uses the list as it is, so the song may be missing. BeatNeat
keeps trying to put it back, and nightly copies still wait.

**If a song isn't back in Plex after 7 days,** the page says that this needs your attention. Sync with
Plex first. If that doesn't help, open **Build**. Each row covers entries recorded together. Check
the files in the question, especially if you changed Plex servers or renamed a playlist.
**Leave it as it is** stops BeatNeat from putting those entries back. This choice cannot be undone.
Plex stays as it is. Once no other songs are waiting, the next copy may lose those songs.

The page says why a copy was not renewed. Activity says it once for each new reason.

- **The program is switched off,** or has another address in **Settings**: the copy stays in the list
  with that reason. Its tick stays, and it goes on when the program is back.
- **BeatNeat was stopped while it wrote a copy:** the list says so. Choose **Continue** or
  **Put the old order back…** there.
- **An AI app** can choose a copy only while you
  [let it apply changes](../automation/safety-model.md#connected-ai-apps-look-and-prepare). When you
  take that back, its choices end. Yours stay.
- **BeatNeat can't read a choice any more:** it doesn't renew that copy. The page and Activity say so.
  Choose it again.
- **Undo of an older night** works only after you undo the newer ones.

### When a change stops in the middle

Nothing goes on by itself. The page shows it first when you open it, and **History** lists it. The
message says what the playlist holds now. Choose one:

- **Continue** brings the playlist into the new order.
- **Put the old order back…** brings back what was there before.
- **Keep it as it is…** leaves everything alone and closes the change.

A long playlist in Plex is emptied and filled again, because that is much faster than moving each
song. **Don't change that playlist in Plex until BeatNeat is done.** The question reminds you.

**History** also has the playlists you made under **Build**. The changes are in
[Activity](activity-undo-and-recovery.md) too.

## Repeated tracks in Plex playlists

Open a playlist on [the Playlists page](#the-playlists-page) and turn on **Remove repeats**. The
number beside the switch says how many there are. **Leave** above the list shows only those.

- The first one stays, the others leave. Tick **Keep here** on a repeat to keep it too.
- Your former removals are still in [Activity](activity-undo-and-recovery.md) with their Undo.
- If a removal stops, the preview shows the playlist name and where it stopped. On the Playlists
  page, choose **Bring back the list as it was before** to restore the saved order, or **Leave it
  as it is** to keep the current list. After you confirm, preview again to see the repeats left.
- The Tools search still finds *Plex playlist repeats*. It opens the page with the switch turned on.

## Make a Plex playlist from an M3U file

Open **Tools > Plex and players > Playlists** and choose **Build or update** at the top. If the page asks you to connect
Plex, choose **Set up Plex** to open the integration setting.

1. Under **1 · Source**, choose **M3U file**. Then select **Open an M3U file…**
   or drop one local `.m3u` or `.m3u8` file on the page.
2. The page checks the file at once. In a read-only window, choose **Check the file**:
   the check keeps its lines, so it asks to switch the window to writing.
   Use the file name or enter a new name. If Plex already has a playlist with that name,
   even a smart playlist, use the suggested name or choose another.
3. Check the song order. BeatNeat keeps the first occurrence of each song and selects
   the first skipped line. Select a line to see how BeatNeat found it or why it was
   left out. **Show only skipped lines** includes repeats. A repeat tells you which
   line was kept.
4. For **Not in Plex yet**, wait for Plex to finish scanning the song and check
   again. For a missing file, check its path. If you want to go ahead without those
   songs, tick **Create it with the … songs that were found**. This choice starts off.
5. Choose **Create playlist…**. Check the name, song count and every line left out,
   then confirm once. Find the new playlist in Plex. Your file, music and other
   playlists stay unchanged. If another playlist took the same name during
   creation, BeatNeat tells you. Undo still acts only on the one it created.

BeatNeat looks for an exact file path or follows a relative path from the playlist's
folder. It can follow a move recorded in Library when only one song fits and the old
path has not been reused. A song has to be in the music folder shared with Plex and
match a single Plex song by path. BeatNeat checks the exact spelling first. It can
recognize the same QNAP folder with or without its volume name. A difference in
capitalization or how accents are stored is fine when only one song fits.
If both spellings belong to separate songs on disk or in Library, BeatNeat
leaves the uncertain match out. It treats ß and ss as different letters.
BeatNeat never guesses from a title or opens a link. If Plex is still adding songs,
BeatNeat tries the list again twice. If it keeps changing, wait for Plex to finish
its scan and check again.
If a song is missing, the check shows the encoding. M3U8 uses UTF-8. M3U accepts the Windows code
page and UTF-16 with a byte order mark.

BeatNeat reads files up to 8 MB and can create a Plex playlist with up to 1,000,000
different songs. BeatNeat refuses a larger list without shortening it. A check lasts
an hour. Check again if anything changes.

To remove the playlist, choose **Undo…** right after creating it, or select the change under
**Activity > From M3U files** and choose **Undo this change…**. If creation was interrupted, check
Plex first. Undo removes an unchanged playlist when BeatNeat has a record of every entry it
added. If there are other entries, Undo keeps the playlist and removes only the entries BeatNeat
confirmed it added. Playing songs or correcting their titles is fine. If Plex did not confirm
which playlist it created, BeatNeat leaves it alone.

If creation stops, check the playlist in Plex before starting another change on
that server. The page says so when it opens and offers both ways to close the change;
**Activity** offers them too. Choose **Undo this change…** if you want to remove the new
playlist. If you already deleted it in Plex, Undo checks that it is gone and closes the change.
To keep a playlist as it is, including edits you made, choose **Keep it as it is…** and
confirm. You cannot undo it here afterwards. This option also works for interrupted
changes made with a recipe. If you switched music libraries, Undo tells you which
one to select again. You can still keep an unfinished playlist on the same server.
If this Plex account can no longer see the playlist, check Plex before you close
the change. Finish any other open playlist change on that server first.

## Rule-based Plex playlists

If an update stopped and someone edited the playlist, you can still choose **Bring back the list
as it was before** or **Leave it as it is**. Check the song counts before you confirm a restore.
Undo brings back the order you saw before restoring. **Keep it as it is** also closes the update.

Selected tracks are a snapshot. Choose **Use current Library selection** to replace them
without retyping your edits. Sorting by BPM shows which tracks have no tempo.
**Same relative order** means songs kept their order among one another. Their numbers
may have changed. If Plex cannot match some files, review their names and choose
**Sync to Plex** or confirm just the matches. With no matches, nothing can be written.

Choose **Build or update** on [the Playlists page](#the-playlists-page).

1. Choose a destination. Create a Plex playlist, pick an existing one by name and number,
   or export a playlist file for Navidrome. Typing filters the list. Choose the entry yourself.
2. Choose **Source**. Use rules, the tracks selected in Library, or an [M3U
   file](#make-a-plex-playlist-from-an-m3u-file). Importing a file has its own Plex preview.
3. For **Rules**, every rule must match. Type part of a name in a text field to see Library
   values and their track counts. You can also type a value of your own.
4. Choose **Order**. When sorting by a field, type to find it. Use **Then by** to break ties.
   Each field has its own direction. Missing values come last, and songs tied on both keep
   their original order. **Smooth transitions** chooses the next song using measurements.

**Change default order** opens **Playlist defaults**. A new recipe starts with this choice
when the source supports it. Existing recipes keep their own order. **Check Plex repeats**
opens the repeat controls. The link beside it opens the saved Plex repeat rules.

Beside it, the page compares the playlist as it is **now** with how it is **after**. This
preview follows every edit and writes nothing, also in a read-only window. Songs that arrive,
leave or move are marked; the chips above the list show one kind alone. Select a song to read why
it is there. The columns **Now** and **After** give its place in both orders.

Plex reads the paths of all its files for each folder it is asked about, so the preview asks about
a song once while the page is open. A recipe that needs more than 40 new folders waits for a
longer pause, and the page says so. A new name asks nothing, and the next edit or leaving the page
ends a preview that runs. **Check again** asks Plex about every song anew.

**Open the page:**

- Choose a saved recipe at the top, or build a new one. The recipe starts as a new playlist.
  When you choose an existing playlist for a new recipe, the recipe takes its name until
  you type one. A saved recipe keeps its own name.
  Type part of a playlist name to narrow the list. Click a result or use the arrows
  and press Enter to choose it. Tab leaves the destination unselected after typing.
- **Plex playlists** in the Library or Review track menu opens it with those tracks. Selected
  songs become a fixed list in the displayed order. With nothing selected, the accepted Library
  or Review filter becomes a rule.
- Large lists open in pages of 250 songs. A song marked **Moved** has a different place number.
  Use **Next** and **Previous** to review the rest.
- If another playlist task is running, the page says what your new selection is waiting for and
  loads it when the task finishes.
- Edits that are not saved stay when you open the page again as it was. Before another recipe, a
  new one or other tracks take their place, the page asks: save, drop the edits or keep editing.

**Rules.** Use genre branch, decade, BPM, key, mood, Energy, Feel or **Recently
fixed**. **Add rule > Another field** includes the title, artist, album artist, other tags, dates,
file format, length, quality and other indexed facts. A rule shows as a chip: click it to change
it, or its × to remove it. A recent rule defaults to 30 days and follows successful changes to
audio in History. Undo removes the original change from that rule. A release date bound such as
**At most 1999** includes full dates in 1999. A very large imported filter may exceed the saved
recipe limit. The app asks you to narrow the filter or pick the tracks directly.

**Order.** **By a field…** sorts ascending or descending. **Randomize** draws an order that is kept
with the recipe: a new song slips in, a song that leaves is taken out, and all others stay in their
order, also after a rename, a move or new tags. Choose **Randomize** again to mix everything anew.

- A random playlist from before 0.9.9 takes a new order once, at its next update. The preview says
  so.
- A song you move outside BeatNeat counts as a new song: only that song gets another place.

Type to find a value in a list. The number beside it counts songs in your library.
A genre branch includes its children and counts each song once. Songs Plex cannot find
or cannot tell apart appear beside the matches. The question names the songs left out.
Only songs with a single match go into Plex. Check the songs that will leave an existing list.

Large Plex playlists may take a long time to fill and may be slow in Plex apps.
**Cancel** stops between parts. If Plex has already changed, open **History** and choose
**Undo** to return to the original order or remove the unfinished new playlist.

There is no need to split a playlist at 500 songs. BeatNeat checks the saved order before
changing Plex. For a small change, it keeps the entries that can stay in place and moves
only the others. If somebody else edits the playlist, check the current order in Plex
before trying again. Use **Arrange** to change the order of songs that appear more than once.
Refreshing a recipe still needs a list without repeats.

The same selection from Library or Review can go to a file for Navidrome. BeatNeat checks
the file size in the preview. The file can hold up to 8 MB of paths. A recipe can match
up to 1,000,000 songs. If a selection is too large to save, try a rule instead.

**Change the playlist.** **Update playlist…** (or **Create playlist…**, **Write playlist file…**)
asks once. With unsaved edits it is called **Save and update playlist…** and saves the recipe
first; when you decline, nothing is saved. BeatNeat then previews the saved recipe again. When that
differs from what the page showed, nothing is written: look at the new preview and choose the
button again. When the change stops after the recipe was saved, the page says that it is saved.
**Save recipe only** keeps your rules without changing Plex or a file. Undo puts back a playlist;
the earlier version of a saved recipe is not kept.

**Undo.** Right after a change, choose **Undo…** below the list. **Activity** lists the changes of
all playlists, of this recipe or from M3U files. The list of all holds the newest 50; a recipe's
own list reaches further back. Select one and choose **Undo this change…**; only the selected
change is undone. Each change is a row in **Activity** too, with the same Undo. An unfinished change
is announced when the page opens and when it happens. When two playlists share a name, their Plex
number tells them apart.

**Playlist files for Navidrome.** Choose **Save to > Playlist file for Navidrome** and select an
`.m3u` path under a [mapped library folder](media-servers.md). Browse opens that folder when
there is one library mapping. Choose a folder in the same mapped library as the tracks. Apply
writes a UTF-8 file with paths relative to the playlist. Navidrome picks it up at its next scan.
With Navidrome enabled, Apply and Undo queue the playlist folder for scanning.

To refresh the file, write the same saved recipe again. It can replace a file
only when the last verified write belongs to that recipe and the file is still exact. BeatNeat
backs it up first. **Undo** restores the prior bytes or removes the exact newly created
file.

**BPM, key and mood tags.** Rules on BPM, key or mood match a track once BeatNeat has read its
BPM, key and mood tags.

- Every scan reads these tags for each new or changed file it reads.
- Songs scanned by an earlier version are read in the background. When songs wait for their
  tags, the program that writes to the Library starts **Reading BPM, key and mood tags** in
  Activity within a few minutes.
- The background read runs at low priority. It reads two files at a time and waits while a scan
  or a change to the Library runs, up to five minutes at a time. Nothing else waits for it.
  **Take over writing** and **Stop** in the status menu pause it, and the program that writes
  next continues it. **Hand writing to the server** and **Give writing back** pause it too,
  after the files it is reading, before the server takes writing.
- Pause, Continue and Cancel work as for other jobs. A read you pause waits for you. A read you
  cancel starts again after a day.
- If the Library's folder does not answer (a NAS asleep, or a network that is not up yet), the
  read pauses. It continues by itself once the folder answers.
- Each song is read once. A song whose tags cannot be read is tried again after a week, or
  when the file changes. **Read BPM, key and mood tags** tries every waiting song at once.
- MP3, MP4, FLAC, Ogg, Opus, WAV, AIFF, MP2 and DSF files have their tags read. WMA, APE,
  WavPack and other formats count as having none.

A track without a BPM, key or mood tag uses BeatNeat's own measurement, when there is one
([Mood, tempo and key overnight](tools.md#mood-tempo-and-key-overnight)). A tag always wins over
a measurement.

An older BPM rule may miss songs after a new measurement. For example, a song you
count at 180 BPM may now show 90. When the rule finds nothing, the preview tells you how many
songs would match at half or double the tempo. Open the BPM rule and tick **Count half and
double tempo too** to add them. This leaves the measured tempo and the sort order alone. It is off
in new and saved rules until you tick it.

Until every track that could match is read, the preview counts the tracks still waiting, and the
playlist cannot be changed. To read them at once, choose **Read BPM, key and mood tags** beside
the warning. If the background read is running, the button makes it read every waiting song at
full speed. The rules wait while the page reads; **Cancel** stops it. Rescan any files the read
could not open after making them accessible again.

With **Rules**, choose **Order > Smooth transitions** to arrange matching tracks. The order starts
at the first track with all three measurements. It favors the same key, a neighboring key on the
same side of the Camelot wheel, or the relative major or minor. Among nearby choices, it favors
gradual changes in BPM and Energy. **As listed** keeps the usual order.
The information button beside the order opens Help.

The rows then show the Camelot key, BPM and measured Energy. The summary counts compatible
transitions and shows the largest tempo and Energy changes. Tracks without a usable key,
BPM or eligible Energy score keep their original order at the end. If key or BPM is missing,
the preview offers **Read BPM, key and mood tags** to index files with unread tags.
The page counts all matches, including songs beyond the first page.

Pick an **Energy** or **Feel** band to match the bands you confirmed in the
[Mood tool](tools.md#confirm-energy-and-feel-for-playlists). The picker shows the model
score ranges, using rounded versions of the splits validated in the local Mood accuracy study.

| Band | Measured model score |
|---|---|
| Low Energy | Below the Energy split of about `0.05` |
| High Energy | Above the Energy split of about `0.05` |
| Negative Feel | Below the Feel split of about `-0.20` |
| Positive Feel | Above the Feel split of about `-0.20` |
| No confirmed band | The model leaves a band unknown at the exact split, below 80% confidence, or before measurement |

The model also needs at least 80% confidence to suggest a band. You can confirm a different
band, and a playlist using named bands follows the confirmed values.
**No confirmed band** matches tracks without a confirmed band.

Choose **Numeric range** to match the current indexed model score, including scores where the
model did not suggest a band. Enter a minimum and maximum. Both endpoints are included.
Measured scores near a band edge are less certain. **Use low-confidence Mood scores in
playlists** is on by default in **Settings > Audio and formats > Formats and conversion**.
Turn it off to use current scores only for bands you confirmed. The setting also
governs Energy when ordering a playlist.
The preview counts otherwise eligible tracks whose requested known band or current measurement
is unavailable. Those tracks are left out of the playlist.

**A playlist in Plex** lists your music playlists, including ones made outside BeatNeat.
Plex chooses the songs in smart playlists, so you cannot pick those. If the list cannot load,
use **Test & Discover** in Plex settings, select the music library and check again.
Choosing an existing list fills in an empty recipe name. Check the playlist name and song
counts before confirming. **Undo** checks that the playlist still matches the change before
putting the songs back. If you added songs to a new playlist, Undo keeps it and removes
only the entries BeatNeat confirmed it added. If an addition to an existing list is uncertain,
choose whether to restore the saved list or leave it alone.
Older changes may also need this choice.

A Review playlist confirmation uses the tracks shown in its preview. If a selected track,
an available library root or a saved setting changes while Apply is preparing the list,
make a fresh preview. A fresh preview also includes any other tracks that have since matched.

When the automation server has writing access, the read-only desktop follows a confirmed change,
its last preview, Undo and recipe deletion as server jobs. Choose **Cancel** while a job is
preparing. If the connection drops during Apply, the window checks the same job again.
After the server verifies the playlist change, the window shows the result and offers **Undo**.

To remove a saved recipe, select it and choose **Delete recipe…**. The confirmation names
the recipe. The playlist and its change history stay available. A deleted recipe has no Undo.

[Playlist automation](../automation/plex.md#rule-based-plex-playlists).

## Plex music sidecars

Plex reads local NFO files from 1.43.5, but doesn't promise to import every field.
BeatNeat writes the fields documented for this format. [Plex music release note](https://forums.plex.tv/t/plex-media-server/30447/718),
[Plex format guidance](https://forums.plex.tv/t/plex-nfo-agent-forum-preview/936104/530),
[Kodi music templates](https://kodi.wiki/view/NFO_files/Templates)

1. Turn on **Settings > Plex and media servers > Sync > Plex music sidecars** and choose a recovery folder.
   While it is off, **Library > Albums > More > Plex music sidecars** says so and opens that setting.
2. In **Library**, right-click one song or album and choose **Plex music sidecars**.
   If the album spans several folders, select a song in the folder you want. With several tracks selected, the page offers to use the first. If you
   change the selection in Library, returning through Tools starts a new check for that
   selection. Check the destination again before confirming.
3. The page checks the folder at once. This only reads. Choose **Album** or **Artist** to see
   that sidecar. It shows where the file goes, what is there now, and each field **in the file
   now** and **after**. A field that another program wrote and BeatNeat does not write is listed
   too, because it leaves the file. Comments, attributes and empty entries that leave are counted
   below the list. **XML** shows the exact text.
4. When a sidecar is there already, tick **Replace the existing sidecar**. Its original goes to
   recovery first. A sidecar with the same content is up to date and needs no write. The page and
   the confirmation say when the existing file can't be read as a sidecar.
5. Choose **Write sidecar…** and confirm the fields and destination. The confirmation includes
   the size and SHA-256 of any existing file. When the folder or the file changed since the check,
   nothing is written and the page reads it again. When the file or its folder can't be written,
   for example because it is read-only, the page names the folder and the reason. **Undo…** is on
   the page and in **Activity**. A track you open during a write is shown after it.
6. Refresh the item in Plex. Then choose **Check what Plex shows** on the page, or in the menu of
   the sidecar's entry in **Activity**. The check needs a configured Plex connection and exact path
   mapping. A match can come from embedded tags or another source. A field Plex does not expose is
   marked **Not shown by Plex**.

Album files go beside the album's tracks or above its numbered disc folders. Artist files
go in the shared artist folder. Export verifies the scanned folder's ownership and reads its
current tags. Artist sort names and MusicBrainz IDs are included when available and consistent.
An ambiguous folder waits for a clearer layout or tags.

If another file appeared during an interrupted write or Undo, choose
[Settle this](activity-undo-and-recovery.md#settle-a-folder-file) in **Activity**.
Compare the local NFO files as plain text and choose what belongs in the folder. This
step does not contact Plex.

For command-line and other clients, see [Plex sidecar operations](../automation/plex.md#plex-music-sidecars).

## Connect to Plex

1. In **Settings > Plex and media servers**, enable Plex, enter your server's URL (for example
   `http://plex.local:32400`) and select **Test & Discover**.
2. The test discovers the music libraries and maps a reachable Windows root to the location Plex
   uses on its own host: the first folder among the Windows music root you entered, the Default
   location and your saved library roots (each with the folders above it) whose name matches the
   last folder of a Plex library location. It tries only those configured folders.
3. Store the Plex token with **Change…**. The setting keeps only the reference
   `keyring:beatneat/plex`.
4. Select **Save** in the save bar.

For example, a music folder that Windows reaches as the mapped drive `X:\Audio` (or the UNC root
`\\example-server\audio`) and that a QNAP NAS running Plex holds as `/shared/audio` maps `X:\Audio` to
`/shared/audio`.

| Setting | Key |
|---|---|
| Plex enabled | `plex_enabled` |
| Server URL | `plex_server_url` |
| Token reference | `plex_credential_ref` |
| Music library | `plex_library_key` |
| Windows root and Plex root | `plex_windows_root`, `plex_server_root` |

These connection settings are machine-local: settings profiles do not carry them.

> [!IMPORTANT]
> The token is sent only as a Plex request header. It is never written to settings, profiles,
> logs, command output or Activity.

Comparison and synchronization never run anonymously: the complete saved server, token, library
and root mapping must pass a test.

- **Test & Discover** makes it in Settings. **Compare** on the page Sync to Plex makes it by itself
  when nobody tested the saved settings yet. It only reads, and then goes on to the comparison.
- The app keeps only a non-reversible digest that identifies the tested configuration, so it is
  still tested after a restart. That proof holds neither the token nor the configuration values.
- Editing the connection settings (also through MCP, the API or the CLI) or replacing the stored
  token invalidates the proof: the next Compare tests again.

If Plex can't be reached, refuses the token, no longer has the music library, or uses another
folder than the mapped one, the page says which of them it is, with buttons to try again and to
the settings. That stays on the page until it is solved. Every comparison and synchronization
still makes a live token and server preflight before it contacts track endpoints.

## Sync modes and blank values

| Mode | What happens |
|---|---|
| **Manual** (default) | You start every comparison and synchronization. |
| **Prepare and show me** | BeatNeat compares the songs it changed and waits for you to confirm in Sync to Plex. |
| **Automatic** (opt-in) | After a verified metadata or artwork Apply, the same immutable preview and selective synchronization run by themselves. |

Choose **Prepare and show me** under **Settings > Plex and media servers > Sync**.
After a write or Undo, open the reminder on **Home**. It remembers the songs even after
you close BeatNeat. A rename uses the new name. A removed copy has no song to compare.
The reminder opens **Sync to Plex** with just those songs, whatever you selected in Library.
These changes start unticked. Tick what you want to send. BeatNeat compares the
selection again before asking once. A split album stays separate unless you tick its merge.
If Plex was unavailable, open the same reminder to try the comparison again.
If you edit a waiting song in another program, rescan it. BeatNeat compares the new
version and keeps the song in the reminder until it matches. Each song leaves the
list separately, even if other songs still need your attention.
Changing the mode or the Plex connection starts a new list.

**When media is blank** decides what happens to values that exist only in Plex:

- **Preserve Existing Plex Value** (the safe default) keeps them.
- **Flag Plex Value for Review** reports the value without overwriting either side.
- **Clear Supported Plex Album/Date Fields** explicitly clears only those two fields.

In a [trusted folder](scanning-and-the-library.md#trust-tags-by-folder), a blank always
leaves the Plex value for review, even if you normally clear albums or dates. Plex needs both
the album and album artist to move a song. A trusted embedded cover takes priority over
a folder image or an ordinary majority. If trusted songs on the same album disagree, the
poster stays in place. Check the covers in Review before comparing again.

An empty Title or Artist and a deleted artwork are always preserved.

**Tools > Plex and players > Sync to Plex** shows once Plex is turned on. Until the setup is
complete, its page says what is missing and offers the Plex settings. Select tracks in Library
and open [**Sync to Plex**](tools.md#sync-to-plex), or choose the folders on its page. The page
compares the songs in parts. The [sync service](../automation/plex.md) can check a large
selection under one confirmation. An HTTP request can name up to 1,000,000 paths.

For a manual comparison, start with **Covers only**, **Tags only**, **Both** or
**Custom fields**. Custom fields starts with no changes ticked. A merge always needs
its own choice. Check the excluded fields and any linked album covers before deciding.
A Plex refresh can change an unticked field. BeatNeat compares the values read back
from Plex with the earlier comparison and reports changes it can verify. A field
that could not be checked needs a fresh comparison.

In Automatic mode a multi-file or Full Auto result is coalesced into one Plex job. Path changes
trigger scans of the affected folders. Metadata-only files can update in the same job without
adding their folders to the scan.

In **Activity**, choose **Undo** on a sync to restore verified fields in Plex. Before you
confirm, you can see the total and check every field, including its old and new lock.
BeatNeat checks the server, library, song or artist, value and
lock again. It removes only locks it added. Later edits and earlier locks stay in place.
The result lists fields left alone or still unverified. Covers and merges stay as they are.

In Automatic mode a file Undo also checks the Plex fields that Apply updated itself.
A separate sync of the same song keeps its own Undo in Activity. A restored
file on its own cannot prove who set a lock. For an earlier sync without a saved copy,
BeatNeat doesn't know whether it was locked before and leaves Plex alone. Choose **Sync to
Plex** to compare restored files yourself, including when Automatic is off.

The desktop's automatic sync (after a Review apply, a cover write, a rename) starts once the write
and any Apply queued behind it have finished. Apply, Bulk Apply, Approve all and Approve & Apply
can continue while the automatic Plex step is running. A cover included in Apply can also be
written during that step. The completed cover queues its own Plex refresh. When the desktop
cannot update Plex (Plex is set up only in part, the sync cannot start, the comparison or the
update stops, or it is cancelled), a banner
says **Plex wasn't updated**, why, and offers **Synchronize now** (and **Open Plex settings** for a
setup gap); it never fails silently. After a **Move to the Recycle Bin**, Plex rescans the folders
the files left; when Plex still lists them, or cannot be asked, the same banner offers
**Synchronize now** to rescan them again.
When you reopen the desktop, saved automatic failures return with **Synchronize now** and the
earlier failure is recorded in Activity. When the comparison identifies individual tracks that
still need attention, the retry keeps those tracks. A retry of a failed rename is a fresh
comparison so Plex can find the new path and rescan the folder the file left.

For a rename or move, automatic sync asks Plex to scan the affected folders first. It looks for
the new tracks using Plex's recent items or exact file paths. An update without a rename can
also look up the title and verify that Plex returned the same file. If Plex still cannot find
a file, the desktop keeps it for the overnight check and offers **Check now** to look through the
Plex music library immediately. This retries synchronization and can update Plex for those
files. Activity shows progress and offers **Cancel**.

The update uses the Library's path for a file written through a mapped drive or its network
share. If a queued path is absent from the Library or outside the Plex mapping, the update
reports the skip and continues with the others. A newer write to a file already being checked
queues another comparison of the latest saved changes.

**Pause** waits for the active Plex request to finish. A manual comparison asks whether to **Continue** that
update or **Keep paused and compare only**. The latter keeps the paused update available and
sends no synchronization requests. **Continue** starts from a fresh comparison of the same
queued files and includes any newer writes that are waiting. Pending work resumes after the
desktop reopens. A paused update waits for you to choose **Continue**. **Cancel** asks first
and clears the remaining work in that update. Ratings, plays and playlist transfers use the
history recorded before the files moved.

**Overnight Plex check** is on by default. During the saved overnight window, whichever of the
desktop and server holds the database writing role asks
Plex what it added. That answer helps narrow the folder scans for unfinished updates and moves.
If Plex is offline, the check tries again within the window. After three nights of failed updates
for a file, **Needs you** and Activity show the reason. **Check now** tries it again
when you choose.

If Bulk Apply stops after writing a file that the Library has yet to record, Plex waits for the
Library to record and verify that file. Other kept files can sync right away.

> [!NOTE]
> A Plex outage never rolls back a successful file transaction; the independent Plex outcome
> appears in Activity for a retry. BeatNeat does not turn Plex's library-wide
> **Prefer local metadata** option on or off, because that would change older tracks whose
> metadata was curated only in Plex. It synchronizes the files it changed and shows Plex-only
> differences for review.

### When a file still needs you

When Plex still differs from a file after the update, the banner shows that file's own reason:
which song, why, and what to do. Activity has one row per file with the same words, and so does
`plex.followup.get` for API, MCP and terminal clients. The banner offers only the steps that can
change something:

- **Plex lists the song under another artist** and BeatNeat leaves that artist, for example
  because it also holds songs of other artists. **Open in Review** shows the song so you can fix
  its artist tags. The tool **Plex artist items** repairs many such artists at once. A song with no
  proposal in Review opens in Library, where **Edit tags** and
  **Research album** can change its tags. **Keep Plex's artist** stops the question for this
  song. You can also fix the match in Plex itself; the next sync or the overnight check then
  clears the banner. **Synchronize now** is not offered, because comparing again changes nothing.
  It comes first only when comparing again can help: Plex did not answer or refused a request,
  or Plex also differs in another tag. Once it comes back with the same reason, the banner
  offers **Open in Review** and **Keep Plex's artist**. While Plex also differs in another tag,
  **Keep Plex's artist** waits until only the artist differs.
- **Plex has no item for the file.** **Check now** looks through the whole Plex music library;
  **Open Plex settings** checks the library and folder mapping.
- **Plex lists more than one item for the file.** Remove or merge the extra item in Plex, then
  use **Synchronize now**.
- **The item Plex returned belongs to another file path.** **Open Plex settings** checks the
  folder mapping; **Synchronize now** tries again.
- **Another difference, a cover Plex did not take or a request that failed.**
  **Synchronize now** sends the update again. It compares only the files a new comparison can
  change; files waiting for Review or Keep Plex's artist stay in the banner.

The status line never says the sync was verified while a file still needs you. When several files
need you, the banner names how many and shows the first one that only you can settle.

**Keep Plex's artist** changes no file and nothing in Plex. BeatNeat remembers it for that song
and the two artist names, across restarts and in the overnight check. If Plex or the tags later
name another artist, BeatNeat asks again. If Plex later differs in another tag of the song too,
the banner asks about that tag. A sync of the song still lists the difference.
The message after **Keep Plex's artist** offers **Undo**, which brings the question back.
Both need writing. In a read-only window, the click says so and asks whether to switch this
window to writing. After the switch, the same **Keep Plex's artist** or **Undo** goes on.
API, MCP and terminal clients use `plex.followup.keep_artist` and `plex.followup.reopen`.
When a later sync of the file finds nothing left to fix (you fixed its tags or the match in
Plex), the file leaves the banner by itself.

## What a sync compares and writes

```mermaid
flowchart TD
  preview["Preview: read Plex track facts and compare"] --> confirm{You confirm}
  confirm --> match{Every path matches a Plex item?}
  match -->|yes| direct["Direct updates: write and lock changed fields"]
  match -->|no| scan["Scan the folders, wait for Plex, retry the paths"]
  scan --> direct
  direct --> covers[Upload covers that differ]
  covers --> artists[Refresh each corrected Plex artist once]
  artists --> verify[Read the tracks again and verify]
```

**The preview.** BeatNeat downloads the matching Plex track facts, compares Title, track
Artist, Album Artist, Album, Date and the artwork content with the current inventory. **Sync to
Plex** lists each track and field with the value in your file, in Plex now and after the sync.
The preview also reports tracks awaiting automatic path discovery and every root scan, direct
field update and artwork refresh it may request. **Pending automatic discovery** is not a manual
step: after the confirmation BeatNeat scans the required folder, waits for Plex and retries the
exact path.

**The writes.** The confirmation changes no media file and no Plex library-wide preference.

- When every selected path already matches, the library scanner is bypassed and only the changed
  fields are updated and verified.
- Changed Title, track Artist and Date values are written and locked on the exact Plex track.
  Album Artist and Album are re-parented together through Plex's section-management route,
  because Plex rejects nested lock parameters for those hierarchy fields.
- Year-only dates become a valid first-of-year Plex date, while the comparison keeps year-level
  equivalence. This works whether **Prefer local metadata** is on or off.
- Artist spellings from a provider count as equivalent only when they share the selected
  proposal's exact recording id.
- Embedded and Plex covers are compared by perceptual image fingerprints, not by presence alone.
  A different cover is uploaded to the album parent. When Album Artist or Album also changes, BeatNeat first waits for Plex to re-parent the track, reloads the new album parent id, and only
  then uploads covers in parallel. Decoded images over Plex's 10 MB upload ceiling are reduced
  safely before the request.
- **Sync to Plex** sends the chosen tags and covers directly. A folder scan stays in the
  requested folders. If it fails, check the result before trying again.
- In an automatic update, after an Artist or Album Artist correction, each verified Plex Artist item is
  refreshed once to fetch its biography, image, genres and background. This lane never invokes
  Plex's Match or Fix Match. After the asynchronous refresh settles, the selected tracks are read
  again, and any drift in Title, Artist, Album Artist, Album, Date or artwork goes through the
  same bounded restoration and verification.
- If a committed file operation changed a path, BeatNeat submits one scan for each shallow
  saved library root at the start, not one scan per file. Path-stable direct updates continue in
  parallel while Plex scans, the library's `refreshing` state is watched with a five-minute safety
  timeout, renamed tracks are resolved after the scan settles, and every track is compared again.

<details>
<summary>How a file is matched to its Plex item</summary>

- Selections of any size are looked up in bounded waves of 64 paths with up to eight parallel
  physical-file index queries. A result is accepted only when the Plex media path identifies the
  configured file.
- Repeated comparisons reuse a 30-day saved path and rating-key identity cache, but always
  batch-fetch fresh Plex metadata for those ids; a stale path is evicted automatically.
- The client requests Plex's nested `Media/Part/file` field and considers every returned media
  part.
- Matching normalizes path case, Unicode and file-system display variants such as straight and
  curly apostrophes. A QNAP mount-prefix alias is accepted only when one result has a unique
  relative folder-and-file-name suffix. Ambiguous matches stay unresolved.
- An exact spelling always wins, and a normalized match is refused when the Plex item's own path
  is another file that still exists in the folder: a renamed copy such as "Don’t You Evah" next to
  the untouched "Don't You Evah" stays unmatched (a folder scan finds it) instead of updating the
  original's Plex item. A genuinely renamed file whose old name is gone still matches its old item
  until Plex rescans it. Such cross-file entries are removed from the saved path cache.
- Spaces are part of a file name: a Plex path with two spaces in a row ("Garth Brooks -  The
  River.mp3") or a trailing space is matched exactly, never with the single-space spelling.
- If Plex has mistagged or renamed a track so that its catalog title bears no relation to the
  file, the physical path still resolves without trusting the title.
- Unresolved small selections keep a title-assisted fallback, then use the complete paged
  physical-path scan. The fallback continues until the wanted path or the end of the response,
  even when Plex omits its optional total-size field, so a file beyond the first page is not
  reported missing. The catalog fallback pages in 1,000-track windows.

</details>

## How a sync chooses the artist and the cover

- Plex synchronization prefers a specific track **Artist** over a generic **Various Artist(s)**
  Album Artist, so compilation-style album credits do not regroup an identified performer under
  Various Artists in Plex. If the track Artist is missing or also generic, a specific Album Artist
  is used as the fallback.
- Provider-recording aliases survive later research runs; loose name similarity is never used.
  Optional display quotation marks do not create a false metadata difference.
- Artwork comparison fingerprints persist in the bounded cache across restarts.
- When several tracks map to the same Plex album parent, synchronization uploads one deterministic
  highest-resolution embedded cover and then verifies every track, avoiding duplicate parallel
  uploads and album-parent races. **Plex poster uploads** (`plex_poster_upload`, *Once per album*)
  uploads each album's canonical cover once on a sync's first pass; or once per track.

## When Plex is slow, busy or cancelled

Plex can acknowledge a scan or a metadata write before the new value appears in later reads, so
BeatNeat retries accepted work over a bounded convergence window.

- A still-valid confirmed preview is reused for the execution after its exact paths, sizes,
  modification times and the Plex configuration are revalidated, which avoids a second preflight
  catalog pass.
- If a folder scan fails or songs stay missing, a reviewed sync leaves them for you to check.
  Other jobs that allow a full scan can ask Plex to scan the Music section once and verify again.
- If the work still cannot converge, the independently safe direct updates complete and the notice
  names the first affected tracks and the mapping or retry action to take, instead of turning the
  whole batch into a generic error.
- A rejected metadata request fails at once instead of spending the convergence window retrying a
  write Plex never accepted. Verification fetches only the pending metadata paths again;
  artwork-only differences are uploaded in their own parallel phase and stay follow-up items only
  if Plex still does not publish the accepted cover.

**Plex busy after a batch.** Right after a batch write Plex rescans the changed files and can be
slow to answer. BeatNeat then asks again after 2, 4, 8 and at most 15 seconds, and never sends a
change to Plex twice. A message says what happened, for example *Plex server is unavailable (no
response within 10 s).* If a batch's Plex step still could not run, the batch's files stay written
and the result lists them with the step to run later: **Library > More > Plex > Duplicate albums in Plex…** (the
duplicate-album audit, which covers the whole library) after a release-id repair, or a Plex Sync of
exactly those files after an artist-name unification.

| Setting (**Settings > Plex and media servers > Waits and retries**) | Default | Effect |
|---|---|---|
| **Busy-server attempts** (`plex_read_retry_attempts`) | 4 | Attempts for a Plex read that does not answer. |
| **Busy-server retry window** (`plex_read_retry_seconds`) | 120 s | The longest retry time per operation. |

**Cancel.** While a comparison or synchronization runs, the global action changes to **Cancel Plex
Sync**. Cancelling takes effect after the current bounded server request, prevents every request not
yet sent, and discards an unfinished preview. If execution had started, Activity
records it as Cancelled and the notice reports how many scan, direct update or refresh requests Plex
had already accepted.

Those requests cannot be recalled and may still finish inside Plex. Cancelling during the preview
sends no synchronization request. A track counts as partly sent when Plex accepted only some
of its changes. An album cover counts for the tracks that share it once Plex accepts the upload.
When BeatNeat needs a fresh comparison before sending, the progress bar covers both steps.

## Waiting for Plex after a batch

After a batch, BeatNeat waits for Plex to scan the changed folders before it checks them.
**Settings > Plex and media servers**:

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **End the wait when Plex has scanned** | `plex_scan_end_on_activity` | On | A batch's wait for Plex ends when Plex's activity list shows no scan of the library any more, instead of waiting for the library's busy flag. |
| **Scan a shared parent folder** | `plex_scan_parent_min_siblings` | 3 sibling folders (0: off) | Several changed album folders of one artist are scanned through the artist folder once. |
| **Parent folder scan: subfolders** | `plex_scan_parent_max_subfolders` | 40 subfolders at most | Only a parent with at most this many subfolders is scanned instead of its changed folders. |
| **Wait while Plex indexes** | `plex_scan_progress_wait_seconds` | 120 s | A batch's wait for Plex to index the files it renamed goes on past its five-minute bound while Plex indexed one of them within this many seconds (0 keeps the bound). |
| **Longest indexing wait** | `plex_scan_wait_max_seconds` | 1800 s | The longest such an extended wait goes on in all. |
| **Plex Artist wait** | `plex_artist_wait` | Until Plex's activity ends | The wait after a sync refreshed Artist entries ends once Plex lists no scan activity; or it follows the library-wide busy flag, up to 300 s. |

## Progress and parallel requests

The Activity strip reports each stage, the completed and total work, and the time remaining.
Indexed-path and catalog-page callbacks estimate the active lookup separately from the in-memory
comparison and update rates; convergence waits report their actual remaining retry window; and
Plex scanner work shows **ETA calculating** until it has enough evidence. Active work never rounds
down to a misleading `0s`; `0s` means done.

- Up to eight independent Plex changes run in parallel while the window stays responsive. The
  path-stable and renamed Full Auto lanes share one service-level ceiling across metadata writes,
  album covers, artist enrichment and scan requests, so both lanes overlap within one application
  instance.
- HTTP 429 and 5xx answers, unavailable servers and timeouts temporarily lower the ceiling and add a
  short cooldown; sustained successful requests restore capacity one lane at a time. Read-only
  physical-path lookups keep their own bounded parallelism.
- Headless API, MCP and CLI callers receive the same ordered `progress_events` in the final result,
  including the stage, elapsed time, estimate and observed rate. Execution results also include the
  process-lifetime `plex_mutation_concurrency` counts: current and peak limits, reductions,
  recoveries, failures, cooldown and average request duration.

> [!WARNING]
> Do not run a second app or MCP writer against the same library. It would multiply the load on
> Plex and break the rule that one process writes the application database.

## Plex work in planned batches

| Setting (Settings > Plex and media servers > Sync, and Automation > Batches and runs) | Key | Default | What it decides |
|---|---|---|---|
| **Tranche Plex re-checks** | `tranche_plex_rechecks` | In the job's Plex step | A tranche's batches leave their delayed Plex re-checks to the job's Plex step, which compares every written file once, one settle delay after the batches' Plex work; or once after each write's last batch; or after every batch. |
| **Plex re-check delay** | `plex_recheck_delay_seconds` | 45 s (15-120 s) | The settle delay before a delayed re-check. |
| **Plex differences kept after a repair** | `plex_retry_kept_differences` | Once per batch | A difference a sync of the batch already sent and Plex kept exactly (an agent's artist name) is reported once, not sent again by the batch's regroup and delayed passes; or every pass repairs it again. |
| **Check posters twice** | `plex_second_poster_recheck` | On | Full Auto checks the album posters a second time, one delay later. |

## Checking written files in Plex

After a write, **`plex.check`** (MCP `plex_check`, `POST /v1/plex/check`, `automation call
plex.check`) tells you, for every file you name, what Plex shows. The file is found by its exact
path, also when it was renamed and Plex made a new item for it (a path from a selection made before
the rename is followed to the file now, and the result says the item was re-keyed), and an item
that holds two files or a file's old name is read part by part.

| Verdict | Meaning |
|---|---|
| **synchronized** | Plex shows what the file says. |
| **different** | The fields that differ: title, artist, album artist, album, date, cover. |
| **not in Plex** | Plex has no item for the file. |
| **misfiled** | Plex lists it under an artist its tags do not name. A song that keeps its original soundtrack or compilation under Various Artists by decision is correct there. |
| **va_split** | A Various Artists album's track under its own artist. |
| **album split** | Its folder's album is in two Plex album containers. |

The result's `resync_paths` are what a re-sync fixes: **`plex.check.resync.preview`**, then
**`plex.check.resync.execute`** with its confirmation, runs the usual Plex sync over them in paced
batches of whole folders and checks them again. Media files are never written.
With **Pause the run**, if every song in a batch fails, BeatNeat stops before the next batch.
**Continue** starts with the next song. Earlier failures stay in the count and on the retry
list through later pauses. If Plex leaves it unclear which songs failed, BeatNeat
keeps the whole batch on the list so you can compare it again.

- **`plex.misfiled.audit`** lists the files Plex holds under an artist their tags do not name, for
  the artists you name, the artists Plex added since a date (an online match to an unrelated name
  shows up there), or the whole library.
- For a folder whose tracks Plex never adds back, **`plex.check.folder`** reports what it finds
  (the files, odd names, attributes unlike the neighbouring folders, a `.plexignore`, Plex's items
  around the folder, old items under the names before a rename) and what to try next: a targeted
  scan of exactly that folder, a forced refresh of it, Plex's scanner log, and as a last resort
  renaming the folder and back.

| **Settings > Plex and media servers > Plex check**: what it decides | Key | Default |
|---|---|---|
| Covers compared | `plex_check_artwork` | on |
| Renamed files followed | `plex_check_follow_renames` | on |
| Various Artists originals accepted | `plex_check_va_originals_correct` | on |
| How similar two names of one act are | `plex_check_misfile_similarity` | 60 % |
| Album splits with the folder's other tracks | `plex_check_album_siblings` | off |
| Re-sync batch | `plex_check_resync_batch_size` | 256 |
| Re-sync pause | `plex_check_resync_pause_seconds` | 30 s |
| Re-sync limit | `plex_check_resync_max_paths` | 5,000 |
| Missing files re-synced | `plex_check_resync_not_in_plex` | on |
| Second check | `plex_check_resync_verify` | on |
| Who owns a Various Artists album | `plex_various_artists_tag_authority` | Keep them under Various Artists |

## Album posters

A Plex album poster can stop loading, go missing, or be a much smaller picture than the cover your
files embed. BeatNeat treats such a poster as not synchronized and repairs it from the files'
own cover; only Plex changes, never a media file.

- **The Plex check.** A poster Plex cannot serve (HTTP 404 or 410, no bytes), or does not list
  while the file embeds a cover, is reported as a missing poster, and a sync or re-sync uploads the
  file's cover. A poster less than half the size of the file's cover counts as a different image, and
  the poster step after a write uploads the cover again, fetches it back to confirm it and tries
  once more if it does not match.
- **The poster audit.** `plex.posters.audit` (read-only) fetches every album poster, or the albums
  you name, and reports each as ok, missing or too small. `plex.posters.misidentified.audit` lists
  the albums that have no poster and no embedded cover, and flags those whose tags look wrong (a
  placeholder such as "[Unknown Album]", or a folder artist the tags do not name) for research.
  A folder named in **Library container folders** (generic names such as Music, Unsorted or
  Downloads by default) is never read as an artist: add the folders your library keeps albums
  in directly, so they are not reported as an artist the tags do not name. Open **Folders
  that aren't artists** in Posters or Research to edit the shared list in **Settings >
  Library and scanning > Folders and scanning > Advanced**.
- **The poster repair.** `plex.posters.repair.preview` shows, for up to 500 albums, the cover most
  of their tracks embed, with its source file, size and votes, for you to check;
  `plex.posters.repair.execute` uploads it with the preview's confirmation and verifies it, and
  `plex.posters.repair.undo` selects the former poster again where Plex still lists it (a poster
  Plex lost cannot come back). Albums whose tracks embed different covers, or none, are held.
- **Large covers.** A cover over Plex's 10 MB upload limit is sent as a JPEG copy; the file's own
  cover is untouched.

| Setting (Settings > Plex and media servers: Plex check and Posters) | Key | Default |
|---|---|---|
| Plex check: unfetchable posters | `plex_check_unfetchable_poster` | Missing poster (or: counts as present) |
| Plex check: poster size | `plex_check_poster_size` | Smaller is different (or: compare only the picture) |
| Plex poster copy: longest side | `plex_poster_upload_max_pixels` | 3000 px (600-8192) |
| Plex poster copy: JPEG quality | `plex_poster_upload_jpeg_quality` | 90 (50-100) |
| Plex poster audit: fetches at once | `plex_poster_audit_workers` | 4 (1-16) |
| Plex poster audit: misidentified albums | `plex_poster_misidentified_check` | Folder and placeholder tags (or: placeholder tags only, off) |
| Library container folders (under Library and scanning) | `library_container_folders` | Music, My Music, Unsorted, Downloads, Backups (folder names, one per line) |
| Plex poster repair: cover choice | `plex_poster_repair_cover_choice` | Strict majority: more than half of the covered tracks (or: the most common cover) |

## Tracks Plex lists under the wrong artist

- **Under Various Artists by mistake.** To find tracks whose tags research already confirmed,
  whose Album Artist names a real artist and which carry no compilation flag, but which Plex still
  lists under **Various Artists**, API, MCP and terminal clients call `plex.misfiled.list` for
  exact paths, saved roots or the whole library. It changes nothing; pass its `paths` to
  `plex.sync.preview` and confirm the sync. Tracks tagged "Various Artists" or flagged as
  compilations are never listed: they stay under Various Artists by design.
- **A wrong online match.** After a sync BeatNeat checks the artist each track is listed under.
  If Plex's online agent matched a newly created artist to an unrelated one (tracks tagged
  "Mark-Almond" shown under "C l i m a t e"), the match is removed and the tracks are checked again,
  but only when every track Plex has under that artist is a library file with the same Album Artist
  tag and the tag is not Various Artists. Otherwise the tracks are shown for review with the artist
  Plex uses, and the automatic update offers **Open in Review** and **Keep Plex's artist** (see
  [When a file still needs you](#when-a-file-still-needs-you)).
- **A near name.** The artist Plex uses must be the same name as the tag apart from letter case,
  spacing and punctuation (a curly apostrophe, a typographic hyphen or slash, "&" for "and"). A
  near name with another first name, such as "Dan O'Day" for tracks tagged "Alan O’Day" (a
  MusicBrainz match), is removed too, also when the track's Album Artist could not be synchronized
  because Plex kept showing the agent's name.

## Regrouping albums after a write

When a write changes a track's album, Plex sometimes keeps the track in its old album container or
files it under an unrelated artist. The regroup rows on **Settings > Plex and media servers** repair that:

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Plex regroup after writes** | `plex_regroup_after_write` | Regroup | When a written track's Plex album container disagrees with its tags after the re-sync, its one-track containers are merged into the album the tags name, verified and journaled (`plex.regroup`); or only reported; or neither. |
| **Plex regroup: absent album** | `plex_regroup_missing_album` | Targeted scan and refresh | When no container carries the tags' album yet, a targeted folder scan and track refresh let Plex create it; or the folder is reported. |
| **Plex regroup scope** | `plex_regroup_scope` | Same folder only | Only containers whose tracks share the album's folder are merged; or wherever the tags agree. |
| **Plex regroup: tags Plex ignored** | `plex_regroup_ignored_tags` | Move each track to its tags' album | A track Plex filed without a track artist and date, or under an unrelated artist in another act's album, is moved on its own to the album its tags name (verified, journaled and undoable). A container of two albums is split, never renamed. Or it is only reported. |
| **Plex post-scan sweep** | `plex_post_scan_sweep` | Check and repair automatically | After any Plex scan, the API server checks the tracks Plex created since the last sweep and repairs the misfiled ones (a re-sync, then the regroup; while the Plex update mode is automatic); or lists them; or does nothing. |
| **Plex regroup: verification checks** | `plex_regroup_verify_attempts` | 4 | A regroup asks Plex again, up to this many times, until the merge has settled before it calls it unverified. |
| **Plex regroup: wait between checks** | `plex_regroup_verify_delay_seconds` | 30 s | The wait between those checks. |
| **Plex regroup: shared containers** | `plex_regroup_shared_containers` | Move the album's tracks | An album's tracks are moved one by one out of a Plex container that also holds other albums' tracks (bound into the confirmation, journaled and undoable); or such a container is refused (`shared_container`). |
| **Duplicate albums across folders** | `plex_album_consolidation_mixed_groups` | Merge each folder's containers | An album Plex split inside one folder is merged even when another folder holds a copy of it; that copy waits for the duplicates pass. Or the whole group is decided as one. |
| **Albums Plex split after writes** | `plex_merge_split_albums_after_writes` | Merge them automatically | After a batched write (the genre repair), one folder's album that Plex split into several albums of one artist and title is merged (recorded and verified, never across folders); or listed for you on Home (**Open Duplicate albums**); or left. Write batches never cut a folder, and a folder is re-synchronized with Plex only once all of it is written. Plex has no automatic Undo for a merge; plays, ratings and playlists are kept. |
| **Stale-frames rewrite: remaining splits** | `stale_frames_rewrite_consolidate` | Consolidate after the check | After the stale-frames rewrite and its Plex refresh, same-folder album splits of one artist and title are consolidated once the check confirmed them (the folder's own containers only); or they are listed for a confirmation with `plex.album_duplicates.consolidate`. |

**Compilation frames written earlier.** An album write aligns the compilation frames (see
[Compilation frames and rule conflicts](settings.md#compilation-frames-and-rule-conflicts)), but files written
before that rule existed may still carry them. `library.stale_frames.audit` lists those files and
`library.stale_frames.rewrite` rewrites their compilation frames, M4A and WMA included. Both
`library.stale_frames.audit` and `.rewrite.preview` find the files you name in `paths`, including
paths on a mapped drive (such as `X:\Audio\...`), as well as through `limit` / `offset`.

## Folder artwork in mixed-album folders

Plex shows a folder's `Folder.jpg` (also `cover`, `front`, `album`, `albumart`, `poster`, `thumb`
or `default` with `.jpg`, `.jpeg`, `.png` or `.tbn`) and Windows Media Player's `AlbumArtSmall.jpg`
and `AlbumArt_{GUID}_Large.jpg`/`_Small.jpg` as the poster of **every** album with tracks in that
folder. In a folder of one album that is the right cover. In a folder that holds many albums (say,
a folder of club tracks from more than a hundred albums), one album's cover becomes everyone's.
Open **Tools > Covers, names and genres > Folder artwork** to compare or repair these images. **Folder artwork…** in
Library or Albums opens the same tool at the selected folder.

1. **Check** a folder, with or without its subfolders. With no folder named, BeatNeat checks the
   library folders and Plex's Windows root.
2. **Shared by several albums** lists the folders where one image stands for many albums. Choose a
   card to see each album's own cover, and the albums without one.
3. Choose **Move the shared image to recovery…** in the bottom bar. For all listed folders,
   use **More > Move the listed shared images to recovery…**. Check the original and recovery
   paths before confirming. **Show all files** lets you copy them. The result shows where each
   image went. Images go to the recovery folder by default. Local images go to the Windows
   Recycle Bin only if you chose it in Settings.
4. **Repair this folder's Plex posters…** then gives each album in Plex its own poster. The cover
   its tracks embed is uploaded and verified. An album whose tracks embed no cover is refreshed, so
   Plex drops the image that is gone. Albums left without a poster are listed as needing a cover:
   embed one through Review and synchronize again.
5. **Undo** brings the images back with their exact bytes and attributes (hidden, system,
   read-only). When a new file has taken the name, the recovery copy is kept. Opening Folder artwork
   again finds the last move if images are still in recovery. Restore Recycle Bin items in
   Windows. Plex sees restored images on its next scan.

Only images move. The images of single-album folders stay, and so do those in your **Intake
folders** and their subfolders. With an empty list, no folder is held back: enter the full path of
each folder you manage by hand. The question covers all the folders you chose. BeatNeat moves
the pictures in small groups and keeps their receipts together for Undo.

For covers of folders that hold one album, see [Folder artwork](tools.md#folder-artwork).

Full Auto's summary and the Plex Sync status name written or synchronized tracks that sit in such
a folder; they never quarantine anything themselves. `plex.compare` reports the case as
`folder_art_override` (see [Automation](../automation.md) and
[How BeatNeat works](../business-logic.md)).

## Duplicate albums under one artist

Plex keeps one album per folder, so the same album in several folders (another collection's copy,
one folder per disc, a stray track in a compilation folder) shows several times under one artist,
even when every tag agrees; tags that disagree (album artist, title spelling, year) split it
further. A large library can hold thousands of such groups, with one album listed half a dozen
times. **Tools > Plex and players > Duplicate albums** (also **Library > More > Plex > Duplicate albums in Plex…**)
combines them in Plex. It uses [the new tool page](tools.md#the-new-tool-page).

1. **Check** reads the whole library, or only the artists you name (put `;` between two names;
   Library's selection fills in its artist). Nothing changes. **Pause** keeps what was compared so
   far, and **Continue** goes on from there. When Plex lists other albums by then, it compares all
   of them again. Leave the artist box empty to check for albums that Plex splits across
   Various Artists and other artists.

   When you name artists, each has its line. An artist whose albums are there once has a green
   check mark. For a name that Plex doesn't have, the details show names that look like it and
   whether your library has tracks by that artist.
2. **Can merge** lists the albums that are one album: how often Plex lists each, why, and the album
   it merges into. **Keep separate** lists the others with the reason. Select a row to see every
   copy with its year, tracks, formats and folders, and the tags that differ. Compare the songs
   side by side by number, title and length. A dash means Plex left out the number or length.
3. Tick the albums and choose **Merge … albums…**. Nothing is ticked for you, because a merge has
   no Undo. BeatNeat reads all the chosen albums again, shows each merge and asks once.
   To try it first, tick a few.
   - An album that Plex lists with other copies, tracks or folders than the check showed is left
     out. The question says how many.
   - BeatNeat looks at each album once more just before its merge. An album that changed while the
     others were merged is left out too, and the result names it.
   - What was left out, or what Plex did not confirm, comes back without its tick, and the third
     column says why. Look at it again before you tick it.
4. The album that stays is the one Plex matched online, then the one with the most tracks, then
   the oldest. BeatNeat then reads Plex again to check that one album holds every track.
5. **More > Show earlier merges** lists what was merged into what.

The heading also names what the check leaves open, so it says that all is well only when it is:

- *could not be read*: Plex did not return all tracks of an album;
- *albums have no artist in Plex*: they were not compared;
- *can't be put right here*: an album in more copies than Plex merges at once.

**Various Artists splits not looked for** in that line means that [their check
box](#various-artists) was off, or that you named artists.

These stay separate unless Plex's match proves them one album:

- different releases, such as two "Greatest Hits" that Plex matched to different albums;
- different album artists, or different MusicBrainz release groups;
- different editions (Deluxe, Live, Mono, Remaster);
- Various Artists titles, years far apart, and Plex's `[Unknown Album]`.

When the copies are in different folders, the detail says so, and the question names these albums.
If both folders hold the same tracks, the merged album lists them twice, so resolve the duplicate
copies first.

When one folder holds two or more copies and another folder one more, only the copies inside a
folder merge (*Merge within each folder, 2 copies stay*). The detail says which copy **Joins it**
and which one is **Stays, other folder**. Plex still lists the album more than once afterwards. Its
row then waits for your choice: **Tick all** leaves it out.
The setting [**Duplicate albums across folders**](#regrouping-albums-after-a-write) decides this.

Tracks keep their play counts, ratings and playlist entries; the duplicate albums' own ratings and
edits are not carried over. A merge lasts across later scans while the files stay unchanged, but a
new folder with the same album becomes a new album again; the lasting fix is to make the tags
agree, which each group's tag disagreements prepare. Media files are never changed.

> [!WARNING]
> There is no automatic Undo of an album merge: Plex does not document splitting a merged album
> back.

## Albums a Plex sync split

When Plex Sync corrects a track's album artist or album, Plex moves the track into a **new** album
of its own, even if that album already exists, so an album synchronized track by track could end
up as one album per track. With merging enabled, sync
merges the albums it split this way right after its changes into the album the folder
already had, or into one of them. The confirmation also warns that
sync can merge empty album entries left when tracks move to a Various Artists album.

- It can also merge an album that Plex had split before:
  - **Sync to Plex** lists it and asks first. One that Plex splits after the comparison is left alone.
  - A sync that does not ask (the automatic update, Full Auto, Bulk Apply, a schedule) merges only
    an album that Plex split inside one folder.
  - It holds an album whose files are in different folders. A folder for each disc counts too.
- It never merges two releases that the Duplicate Albums rules keep apart.
- **Activity** names each merged album, and each album that a sync held. To merge a held album, open
  **Tools > Plex and players > Duplicate albums**.
- Each merge is journaled (see **More > Show earlier merges** in Duplicate albums) and
  verified.
- The results name each merge and any split left, and the folders whose files disagree on the album
  artist (Plex then lists the album under two artists; make the album-artist tags agree to fix
  that).
- Older splits that no sync merged are not merged automatically; **Duplicate Albums** lists them.

## Playlists when files move

Plex makes a new item whenever a file's path changes, and its next scan deletes the old item
together with its entries in your playlists. Paths change when Apply, Full Auto or an Artist Names
unify renames a file, when a WAV or SHN is converted to FLAC with *Replace originals*, when a
duplicate copy is removed, on a Library Delete, and on the Undo of a rename or write.

With **Settings > Plex and media servers > Sync > Playlists** on (the default), BeatNeat first notes where each
moving file appears in your regular (non-smart) Plex playlists. When the new file, the FLAC or the
copy you kept is in Plex, it takes the same place in each playlist: at once for a kept duplicate
Plex already knows, otherwise when Plex Sync (automatic or manual) finds the new file.

- If the replacement was already on the list, BeatNeat keeps that entry. If the song being
  moved appeared twice, each place can follow it.
- An entry Plex already pointed at another copy of the song is left alone.
- Smart playlists are rules and are never changed.

**After a batch that stopped** (0.8.65). A Bulk Apply that stopped part-way used to leave the
places of its moved files unplaced. At the next start, or at the first Plex Sync after it, BeatNeat checks such notes of the last 30 days: when the file's own journal shows a finished
rename and the new file is there with exactly the written content, the song takes its old place.
Nothing happens while Plex is off or does not answer; the next start looks again.

**After an interruption**, if BeatNeat couldn’t confirm which entry it added, it leaves
the playlist alone until you choose. This also applies after you restart BeatNeat or undo
the file change. A second copy of the same song could be one you added yourself.
Open **Playlists** to choose. You can also do this if a retry makes no progress.
Choose **Bring back the list as it was before** to replace the current order, including later
edits, with the saved copy. You can undo that restore here while the restored list is unchanged.
Choose **Leave it as it is** to close the change without editing Plex.

The same page lists a playlist when a song has waited more than 7 days and holds up a
[nightly copy](#renew-a-copy-every-night).

Entries that could not be placed yet are listed by `plex.playlists.carry.list` (*waiting* for
Plex, *failed*, or *needs successor* when a Library Delete named no file to take the removed file's
place). `plex.playlists.carry.preview` and `.execute` retry them, name that file or dismiss them,
and `plex.playlists.snapshot` saves all playlists to a report first if you want a backup (see
[Automation](../automation.md)).

## Ratings and plays when files move

The new item Plex makes for a renamed file starts without your stars and plays unless Plex matches
it to the same track as before (the same agent match), and it never keeps the old item's
collections and labels. With **Settings > Plex and media servers > Sync > Ratings and plays** set to *Carry them to the
renamed file* (`plex_rename_user_data_carry` = `carry`, the default), BeatNeat notes, before a
file moves, its Plex item's stars, play count, collections, labels and the moods and genres you
edited in Plex. This covers Apply and bulk Apply, Full Auto, an Artist Names unify, Rename and its
Undo, conversions that replace a file, and the names the genre repair and the other tools shorten
to fit. A file whose Plex item has none of these is not noted.

When Plex Sync (automatic or manual) finds the renamed file, its new item receives:

- the stars, unless it already has stars of its own;
- the plays (one play each, so the last-played time becomes the sync's time), unless Plex already
  shows them because it matched the same track;
- the collections, labels, moods and genres it lacks.

Every change is read back and journaled. If Plex refused every change, the next sync of that file
tries again. If Plex indexed the file on its own, `plex.renames.user_data.carry.preview` and
`.execute` give the data now; `plex.renames.user_data.list` shows what was noted and carried, and
`plex.renames.user_data.undo` takes a carry back.

**After a batch that stopped** (0.8.65). A Bulk Apply that stopped part-way used to close the
notes of all its files as "the file did not move", also for files that had moved. At the next
start, or at the first Plex Sync after it, BeatNeat checks such notes of the last 30 days.
When the file's own journal shows a finished rename that was not undone, and the new file is
there with exactly the written content, the note is made again and carried as above, with the
same Undo. Nothing happens while Plex is off or does not answer; the next start looks again.

Removed files are not renames: the duplicate removal gives a removed copy's stars and plays to the
copy it keeps on its own (**Duplicate copies: user data**). Skips are not carried, and Plex keeps
these values for the account of the Plex token (the server owner's).

### When a song comes back from recovery

BeatNeat checks that the file still matches the restored song before sending its saved stars,
plays, tags or playlist changes. If the file changed, check **Activity**. When Plex lists several
paths as one song, BeatNeat gives it one play count. Plays already in Plex stay. If Plex has no
plays, BeatNeat uses the highest saved count. A transfer of up to 1,000 plays that leaves more
to restore is marked incomplete. BeatNeat keeps the original count.

If a transfer stops, BeatNeat checks what Plex received before it continues. It leaves uncertain
play counts alone. It checks the order and number of playlist entries before reporting a place
restored. If someone edited a local M3U playlist and two lines could be the right one, Undo leaves
the playlist alone and names it in the result.

## Removed files and Plex's trash

Removing files (duplicate copies, a planned duplicates run, Library Delete) also asks Plex to
rescan the folders the removed files left, once, and then checks that Plex no longer lists them; a
restore from recovery does the same for the restored files' folders. The result's `plex_rescan`
says whether Plex agrees.

> [!TIP]
> If Plex still lists removed files, check its "Empty trash automatically after every scan" setting
> (in Plex Web: Settings, then Library). With it off, Plex keeps them, marked unavailable, until you empty
> its trash.

## One spelling per artist

Plex lists every exact album-artist spelling as its own artist, so one band can appear several
times: "AC/DC" and "AC⁄DC" (a look-alike an older tagger wrote for "/"), "Blink‐182" and
"blink‐182", "Eagles" and "The Eagles", "Missy Elliott feat. Da Brat". **Library > More > Tags and names > Artist name spellings…**
(or **Tools > Covers, names and genres > Artist names**) gives every artist one exact spelling. It has the
[new tool page](tools.md#the-new-tool-page); from Library it starts with the selected track's artist
in its find box. Run it before **Duplicate albums**.

1. **Check** reads your files and Plex and writes nothing. To look for less, type any spelling in
   **Find an artist** or choose what to **Look for**: plain spellings, featured credits, or names
   written in another alphabet. The line below the result counts what the check left out:
   - files that could not be read at the last scan, or were not there because a drive was away;
   - files in your intake folders;
   - files with several artists in one tag.

   "Every artist has one spelling" appears only when nothing was left out, Plex answered and no
   artist is left that this tool can't put right.

   When you type a name, the list answers it too when there is nothing to change: an artist whose
   files all have one spelling stands there with a green check mark, and a name that no file has
   comes with the names in your library that look like it. **Check …** looks one of those up.
2. Each row is an artist with its spellings. A spelling shows how many files have it, and the one
   to use is marked. **To change** counts the files that would change. **Chosen by** says who chose:
   *Plex*, *MusicBrainz*, *Most files*, *Your alphabet*, *Preferred spelling* or *You*. The buttons
   above the table sort the artists.

   Your pick comes first, then your preferred spellings, then the name in your alphabet
   when that setting is on. Plex and the other sources come next. If the library already
   uses the name MusicBrainz found, each file with that name needs evidence of the same
   artist. When the names belong together you can choose either spelling. Otherwise
   **Also aliases, typos and accents** keeps them separate too.

   When a name still needs a lookup, choose **Look up names…** beside the result.
   The question explains what BeatNeat sends. After the lookup BeatNeat checks the
   spellings again. You can still pick another spelling before you confirm a write.

   | Button | The artists |
   |---|---|
   | **Ready** | The spellings differ only in look-alikes, case, dashes, quotes, "The", "&"/"and" or spacing, or a featured guest is part of the name. Ticked for you, except when Plex would merge artists. An artist whose files already agree is here too while Plex lists it more than once: **To change** says 0, and only Plex changes. |
   | **Needs your choice** | Plex knows two such artists, or MusicBrainz names the artist differently. Pick a spelling first. |
   | **Aliases and typos** | MusicBrainz knows another name (BTO, a former name), accents differ, or a credit like "X & His Orchestra". Tick the artist to change these too. |
   | **Kept separate** | They are different artists. They never change. |

3. **Click a spelling** to use it. The row is ticked and **Chosen by** becomes *You*. Nothing is
   saved or written yet, so this also works in a read-only window. With the keyboard, **Left** and
   **Right** move between the spellings and **Space** picks one, or ticks the row.
   - BeatNeat can't undo a merge in Plex. An artist that *merges in Plex* therefore waits for your
     own tick. So does every artist when your backup setting keeps no originals.
   - A row shows up to four spellings. Select it to see them all, with who uses each, what else
     changes and what Plex lists.
   - **Type another spelling…** selects a listed spelling just like a click. You can choose
     either direction for an accent or alias. Check that the files belong to one artist in
     the preview. A new spelling must match the same artist and use no look-alikes.
   - Your own pick comes before **Band's preferred spellings** and every other rule. It can be the
     other name of an artist listed there. The row then says *Your choice. The preferred spelling
     is …*, and **More > Remove my choice** returns to that spelling.
   - **Settings > Tags and names > Artist names > Artist name spelling** decides whether Plex's or
     MusicBrainz's spelling is marked first.
4. **Unify … artists…** plans the ticked artists, shows every change and asks once. Your own picks
   among them are saved as your choices before the plan, also when you cancel then.
   - Only the artist and album artist tags are written, with verified backups. Files are renamed
     by your naming template, and the lines of local playlists that name them are updated.
   - With **Merge the artists in Plex too** ticked, Plex is synchronized. Duplicate Plex artists
     whose tracks all carry the spelling are merged.
   - The question names every Plex artist that is merged into another, with its number of songs. It
     also names those that can't be merged now, with the reason.
   - Plex can split an album while the names of its songs change. BeatNeat then joins the new parts
     again, which has no Undo. The question lists these albums.
   - An artist that changed since the check is left out, so nothing is written that you did not
     see. The question says how many. Check again to see them. It also says when fewer files change
     than the check showed.
   - When you tick two artists and one of them has the other's name as an alias, the files take the
     name of the first. The question says so.
   - One go takes up to 64 artists and 256 files. Artists beyond that stay ticked for the next one.
   - Afterwards the finished artists leave the list, and you can go on with the others at once. An
     artist that was not finished waits for **Check again**. Select it to see why.
5. **Undo…** restores the files (names and tags) from their backups and puts their playlist lines
   back. A Plex artist merge is not undone automatically (Plex Web's *Split Apart* does it).

**More** has the rest: **Remove my choice** for the selected artist, **Show my choices**, **Show the
journal** (every unification, merge and choice) and [**Look up names in your
alphabet…**](review-and-apply.md#artist-names-in-your-own-alphabet). **Show every step** lists every
renamed file and every merged Plex artist.

**Which Plex artists are merged.** Only the ones the preview found, because Plex can't undo a merge.
BeatNeat looks at them again right before each merge:

- An artist that appeared in Plex after the preview stays as it is.
- An artist that has more songs, another name or another online match than at the preview isn't
  merged. Songs this run changed itself don't count. This also holds when the change came while an
  earlier artist was being merged.
- If Plex has no artist with the chosen spelling yet, there is nothing to merge into. Plex adds it
  after the files are written; the merge waits for a later check.

Your files are changed in every case, and the results say which artists weren't merged and why. Such
an artist loses its tick. To merge it, choose **Check again** and tick it. When no file is left to
change, the question names only the merges in Plex and says that no file is written.

**Local playlists.** The lines of M3U and M3U8 playlists change in the same step as the songs they
name. The preview lists each line. It reads the playlists the last playlist check found and
searches no folder:

- If no check has run yet, or **Use the playlist index** is off, the preview says so. Choose
  **Check for new playlists now** in **Settings > Tags and names > File and folder names**, then
  preview again.
- A playlist that can't be updated is named with the reason. The songs are still changed, and its
  lines to them stop working. This includes the playlists of a library folder that isn't available
  now.
- A song in very many playlists (more than about 17) gets its new tags but keeps its file name, so
  its lines stay right. The preview names it.
- The confirmation lists up to 2,000 lines and says how many more change.
- If another program holds a playlist open, only the songs it names are left out. The result names
  the playlist.
- If you stop a long run, the playlists are right for the songs changed so far.
- Undo puts back only its own lines. It stops if you edited a playlist since, and then says why and
  how many files are left. Undo again to go on with them.

**Files a unification leaves out.** The plan leaves out every file that cannot be written safely
and logs it as *not unified* with the reason: a damaged source (its integrity check found damage), a
file whose audio is not what its extension says (for example AAC audio named `.mp3`, or a tag
followed by data that is not audio), or a damaged container. Replace or repair such a file, scan and
audit it, and check again. If a file still fails while it is being written, the other files are
written anyway: every file is first restored from its backup, the failing file is left out, and the
rest are written again.

The result then says how many files could not be written, and **Show every step** lists each file that *failed, left unchanged* and
each file *not written*. The log also lists the Plex albums the unification's sync merged after
splitting them, any album still split in a folder, and the folders whose album-artist tags file one
album under two Plex artists.

**How a batch waits for Plex.** Artist Names batches spend most of their time waiting for Plex after
the files are written. A unification tells Plex to scan the renamed files' folders and watches for
the new items Plex creates, instead of searching Plex for every file (each such search costs Plex a
pass over the whole library), so it continues seconds after Plex has the last file. Plex scans the
folders one after another; when that takes longer than five minutes, the batch keeps waiting as long
as Plex is still indexing its files, instead of asking Plex to rescan the whole library.

With **Artist-name unification: Synchronize every Plex field of the unified files**
(`artist_unify_plex_sync_all_fields`, on), the batch's own Plex sync also restores the date and
cover Plex dropped when it re-added a renamed file, so no separate Plex Sync of the batch is needed.
Each batch's result shows how long each step took (`timing`).

| Setting (**Settings > Plex and media servers > Albums and scans**) | Default | Effect |
|---|---|---|
| **Wait while Plex indexes** (`plex_scan_progress_wait_seconds`) | 120 s | Keep waiting while Plex indexed a file this recently. |
| **Longest indexing wait** (`plex_scan_wait_max_seconds`) | 30 minutes | The longest wait in all. |

After a unification, approvals and Full Auto write the canonical spelling too, instead of keeping a
file's variant; a locked artist stays as it is. Approvals also write an artist in the spelling the
Library (and Plex) already uses for that act (**Settings > Tags and names > Artist names > Approved credit spelling**,
`approved_credit_spelling`). See [Automation](../automation.md) and
[How BeatNeat works](../business-logic/plex-synchronization.md#artist-names).

## Various Artists

**One Various Artists artist.** Plex can end up with several "Various Artists" artists: the one
its online agent matched, MusicBrainz's Various Artists that Plex names in another language
("Vários artistas"), and unmatched ones Plex creates when a sync files a new compilation. A search
for Various Artists then shows each with only some of the compilations.

- The automation operations `plex.artists.various.consolidate.preview` and `.execute` merge them
  all into the one Plex matched, titled "Various Artists" (an artist matched to another act that
  happens to be called "Various" is left alone). Preview first, then execute with its confirmation
  id; each merge is journaled and checked, and play counts, ratings and playlists stay with the
  tracks.
- The same operations give that artist the sort title "Various Artists" (locked, so Plex's agent
  keeps it) when Plex sorted it under another name, so it no longer files under another letter.
  This runs even when there is nothing left to merge.
- With **Various Artists items** on (Settings > Plex and media servers, on by default), every Plex sync
  merges a new Various Artists artist it created at once, so they stop appearing.

**Various Artists albums that Plex shows once per artist.** A compilation whose files say album
artist **Various Artists** (or that have no album artist but the compilation flag set) belongs
together under Various Artists in Plex. Filed under each track's own artist instead, Plex shows the
album once per artist ("The Best Of Jukebox Rock" once by Jodie Sands, once by Guy Mitchell and so
on, all with the same name and cover). Every Plex sync therefore files these tracks under Various
Artists and merges the folder's album containers (and the empty ones the tracks left); the Plex
check reports a track under another artist as **va_split**; and a soundtrack credited to its
composer stays the composer's album.

| Setting (**Settings > Plex and media servers**) | Default | Choices |
|---|---|---|
| **Plex check: Various Artists albums** (`plex_various_artists_tag_authority`) | *Keep them under Various Artists* | or *Let the track artist own them*. |
| **Plex check: Various Artists tags filed** (`plex_various_artists_split_repair_scope`) | *Decided Various Artists tags only* | or *Every Various Artists-tagged track*. |
| **Plex check: convention albums** (`plex_various_artists_convention_albums`) | Comedy, Test Tones | Album titles always filed under Various Artists. |

**Only decided Various Artists tags.** Hits collections are often ripped with album artist Various
Artists although their songs belong to artists and original albums. With *Decided Various Artists
tags only*, a track is filed under Various Artists only when that album artist was decided: BeatNeat wrote it, research found the song's original is a soundtrack or compilation, you kept the
tags in Review as "Verified correct as is", or the album is one of the convention albums. The other
tracks stay where Plex has them: the Various Artists Splits audit lists them as **needs research**
with their counts (research them, and each takes its artist's original album or a decided Various
Artists album), the repair leaves them, and the Plex check calls them **va_needs_research**.

**Repair the whole library.** In **Tools > Plex and players > Duplicate albums**:

1. Tick **Also find Various Artists albums that Plex splits** and choose **Check**. It reads every
   Plex track, so it takes longer. It covers the whole library, not single artists.
2. Choose **Various Artists splits** above the results. Each row is one folder.
3. Tick the folders and choose **File … albums…**. To try it first, tick one or two. BeatNeat asks
   once before Plex changes. There is no Undo.
   - A folder where Plex lists other tracks than the check showed is left out, and the question
     says so.
   - A folder that was only partly filed stays in the list with what is left.

Some folders are listed but cannot be ticked, and the heading counts them:

- all of them, when **Plex check: Various Artists albums** lets the track artist own them;
- folders whose Various Artists tags nobody has decided yet: research their tracks first.

*Tracks could not be compared* counts tracks in Plex whose files are not in your library or could
not be read. Scan your library, then check again.

The same in automation:

1. `automation call plex.various_artists_splits.audit` (MCP `plex_various_artists_splits_audit`,
   `POST /v1/plex/various-artists-splits/audit`) returns the counts, the folder albums and the
   album titles.
2. `plex.various_artists_splits.repair.preview` with `{"limit": 50}` for a pilot (or no limit for
   all), then `plex.various_artists_splits.repair.execute` with its `paths` and `confirmation_id`
   (best as an operation run: it pauses between batches and can be stopped and resumed).
3. `plex.various_artists_splits.journal` lists each repaired track with what Plex showed before.

Media files are never written; Plex's album merges are journaled and verified but not undone by
the tool.

## Joint credits and credited names

An album artist such as "Eric Burdon & War" joins two acts. When the files carry the MusicBrainz id
of only one of them, Plex files the album under that act alone.

- `library.joint_credit_ids.audit` (read-only) lists the files whose joint album-artist credit has
  fewer MusicBrainz artist ids than acts. `library.joint_credit_ids.preview`, `.execute` and
  `.undo` rewrite the ids to the full credit's, in the credit's order, through the usual verified
  metadata transaction with a backup and Undo.
- The Plex check diagnoses such a credit (its ids name only one member), leaves it out of the
  re-sync and offers the rewrite.
- One act credited under a joint-looking name (War, credited as "Eric Burdon & War") is accepted by
  the Plex check (`credited_name`) and never re-synced.
- A MusicBrainz name or alias for the same artist also counts as a credited name. A conflicting
  artist ID keeps the difference visible.
- An agent-matched album can drop a leading **A**, **An** or **The** and still count as the same
  title. The check continues to show other differences.
- A possessive or generic tail ("and His Orchestra", "& Family") is not an act of its own, and
  before a credit is called joint, a cached MusicBrainz artist search for the whole credit checks
  whether one artist carries the whole name.

| Setting (Settings > Plex and media servers > Plex check) | Key | Default |
|---|---|---|
| Plex check: joint credits' ids | `plex_check_joint_credit_ids` | Diagnose and offer the id rewrite (or: diagnose only, neither) |
| Joint credits: members' ids | `joint_credit_ids_lookups` | Cached answers, then a MusicBrainz lookup (or: cached answers only) |
| Plex check: credited names | `plex_check_credited_names` | Accept the credited name (or: report it; never re-synced) |
| Plex check: leading album article | `plex_check_leading_album_article` | Allow a leading article difference |
| Joint credits: non-act tails | `joint_credit_non_act_tails` | Not acts (or: split them as acts) |
| Joint credits: single-artist check | `joint_credit_single_artist_check` | Search MusicBrainz artists (or: no search) |

## Plex artist items

Plex lists your music under artist items by the album-artist tag, and its online agent can rename
an item or file another act's songs under one: the only Jay-Z item may be titled "JAŸ-Z" while
every file says "Jay‐Z", or an item called "Dan O'Day" may hold Alan O'Day's "Undercover Angel".
**Tools > Plex and players > Plex artist items** (also **Library > More > Plex > Plex artist items…**) finds and
repairs these in Plex. Your files never change. It uses [the new tool
page](tools.md#the-new-tool-page).

1. **Check** reads every artist in Plex, or only those you name (put `;` between two names).
   Nothing changes. **Cancel…** ends it; a new check then starts over.

   When you name artists, each has its line, in your order:
   - one that needs a change, as below;
   - one that is right, with a green check mark and nothing to tick;
   - one that Plex doesn't have, as **Not in Plex**. Its details say whether your library has
     tracks by that name (**Open Sync to Plex** then compares them) and which names in Plex look
     like it. **Check …** looks one of those up instead.

   Small and capital letters, accents, punctuation, a leading *The*, and *&* or *and* make no
   difference. A part of a name finds every artist that has it.
2. The buttons above the results show one kind at a time, each with its count. A kind without a
   result has no button:
   - **All**: everything you named (only after a check of names);
   - **To repair**, and in it **Title spelled differently**, **Holds another act's tracks** and
     **Several acts**;
   - **Merge duplicates** lists the artists whose entries can be joined.
   - **Not repaired here**, with the reason. An artist with tracks that BeatNeat could not
     compare is here too, because nobody knows whether they agree;
   - **Agree**: nothing to do (the first 1,000 are listed).

   The heading sums it up, such as *3 artists checked: 1 to repair, 1 is right, 1 is not in
   Plex.*, and names what is left open, such as *3 can't be put right here*.
3. Select an artist to see what its tracks say, its online match and what would change.
   **Everything BeatNeat read** opens the full account. If spellings need a decision,
   **Open Artist names** fills in that artist for you.
4. Tick the artists and choose **Repair … artists…**. BeatNeat reads them again, shows every
   change and asks once. Up to 256 change in one go. Repairs and merges ticked together are one
   question too: it names what can be undone and what can't. The repairs go first. When one of
   them doesn't end as planned, nothing is merged.
5. **Undo repairs…** restores the title, sort title, both locks and online match. BeatNeat
   checks all five before writing. If any changed since the repair, the artist stays as it is
   and you see which details changed. BeatNeat checks again after Undo. If Plex refused a step,
   you can try again when the details still match the repair or the last completed step.
   Tracks that were moved stay where their tags put them. The same Undo is in
   [Activity](activity-undo-and-recovery.md#undo-covers-names-and-plex-artist-items), for the whole
   repair or for one artist.

What a repair does:

- It sets the title to the spelling BeatNeat uses for that artist (your choice first) and locks it,
  so Plex does not change it back.
- An item that holds only another act's tracks loses its wrong online match, or its tracks move to
  the item already named for their act.
- In an item with several acts, the other acts' tracks move to the artist and album their tags
  name. **Open Sync to Plex** then brings the dates and posters of those albums in step.
- BeatNeat reads Plex again to check every item.

**Settings > Plex and media servers > Artists and agent matches > Plex artist repair** decides whether titles are locked, whether a wrong
agent match is removed, whether songs are moved, and whether a collaboration's songs filed under one
of its acts are moved too (off by default).

**Sort titles.** The question shows each title and lock BeatNeat sends. When the new name
needs no separate sort title, a blank one stays blank. Plex can also hide a sort title that
matches the name. An item whose sort title still names
someone else (such as "Benny Goodman" sorted under "Arthur Clough/Brunswick Qt.") is listed as
repairable.

**Merge duplicates.** An artist with two or more items (a local "Alan O’Day" next to the online
"Alan O’Day") is one row. The detail says which item keeps the tracks, which join it and which stay
apart. Tick the artists and choose **Merge … artists…**. Merges and repairs that move tracks
start unticked because Undo cannot put those tracks back.

- The item that stays is the one Plex matched online under BeatNeat's spelling, when there is one.
- The albums and tracks of the others move under it. Tracks keep their plays, ratings and playlists.
- Its title is set to that spelling when it has another.
- An artist that Plex lists with other items or tracks than the check showed is left out, also
  when Plex added an item for it since the check, or changed it while the others were merged.
- What was left out, or what Plex did not confirm, comes back without its tick and says why.
- When Plex merges the items but refuses the title, the result says so. The artist stays in the
  list, so you can repair the title.
- A merge has no Undo. **Undo repairs…** still takes back the repairs you made before it.

Not merged here:

- an artist whose spelling is undecided (often two items matched to two different online artists:
  check them in Plex Web, or choose the spelling in **Library > More > Tags and names > Artist name spellings…**);
- an item that also holds other artists' songs (repair it first);
- with **Settings > Plex and media servers > Artists and agent matches > Plex artist merge** on (the default), an item whose songs are
  tagged with another spelling (unify the tags in **Library > More > Tags and names > Artist name spellings…**, which merges the
  items too).

When two or more of an artist's items are matched by the online agent under different spellings
("5th Dimension" and "The 5th Dimension"), **Settings > Plex and media servers > Artists and agent matches > Merge spelling, several matches** chooses the spelling:

- **MusicBrainz spelling (default)** keeps the item whose title is the artist's MusicBrainz name as
  BeatNeat already knows it from your files' research (no lookup is made).
- **Spelling of the item with more tracks** keeps the item holding most of the artist's songs.
- **Leave for review** merges none of them.

The other matched items then merge into the kept one. When MusicBrainz agrees with none of the
titles, the songs belong to several MusicBrainz artists, or two items tie, the artist is left for
you (the details say why).

> [!WARNING]
> A merge is checked by reading Plex again, but BeatNeat does not undo it: Plex has no way to
> restore merged items, so the journal keeps every merged item for a manual reversal.

## Plex agent matches of same-named acts

Two acts can share a name, and Plex's agent may match an artist to the wrong one (for example, the
files of one band carry the MusicBrainz id of another band of the same name). **Settings > Plex and media servers**, below the Plex regroup rows:

- **Plex agent matches of same-named acts** (`plex_agent_mismatch_detection`, *Compare MusicBrainz
  ids*): such an artist is found from its files' MusicBrainz artist ids.
- **Plex agent mismatch: fix** (`plex_agent_mismatch_fix`, *Match the right entry, else unmatch*)
  and **Plex agent mismatch: files that agree** (`plex_agent_mismatch_min_files`, 2): the artist is
  matched to the right entry, or unmatched (`plex.artists.agent_mismatch.preview`, after a
  confirmation; undoable).
- **Plex agent match: reviewer's choice** (`plex_agent_match_reviewer_override`, *Override with the
  confirmation*): your choice of the right Fix Match entry is applied even when the files carry the
  wrong act's MusicBrainz id, after the preview's confirmation.
- **Plex agent match: identity check** (`plex_agent_match_identity_check`, *Weigh names,
  descriptions and years*): the entries are weighed against the artist's folders, tags and years; an
  entry of another name is refused.
- **Plex agent match: files' MusicBrainz ids** (`plex_agent_match_file_ids`, *List and offer the
  rewrite*): the files that name the wrong act are listed with an undoable rewrite
  (`plex.artists.agent_mismatch.file_ids.preview`).
- **Plex agent match: same-name acts** (`plex_agent_match_same_name_acts`, *Keep same-name acts
  apart*): when one Plex artist holds two acts of the same name, a file whose own MusicBrainz id
  names the other act keeps it, as a different act of the same name, and is never offered the id
  rewrite; or
  every contradicting file is offered.
- **Plex agent match: same-name split** (`plex_agent_match_split_offer`, *Offer the split*): you are
  offered the majority act's MusicBrainz id for its files that carry none, so Plex may then tell
  the two acts apart (not guaranteed); or only the split is noted.

## Plex health and database backups

| Setting (Settings > Plex and media servers > Artists and agent matches) | Key | Default | What it decides |
|---|---|---|---|
| **Plex database folder** | `plex_database_folder` | Not set (this computer only) | Plex's `Plug-in Support\Databases` folder, if this computer can reach it. |
| **Plex database backups** | `plex_database_backup_check` | When the folder is reachable | `system.status` and `plex.status` report failed, stale or missing Plex database backups with the next steps; or they do not check. |
| **Plex database backups: maximum age** | `plex_database_backup_max_age_days` | 7 days | How old Plex's newest good database backup may be before it is reported stale. |
| **Plex database backups: from Plex's logs** | `plex_database_backup_fallback` | From Plex's logs | Without a reachable database folder, the backup task's runs are read from Plex's own log download (read-only, redacted) and its scheduled tasks; or the check reports `not_configured`. |
| **Plex database backups: log reads** | `plex_database_backup_log_hours` | 12 h (1-168) | How long an answer read from Plex's log download is reused. |
| **Plex outage alert** | `plex_outage_alert_minutes` | 30 min | After this long without an answer, `system.status` and `plex.status` say Plex is down and what to do. |
| **Plex health check** | `plex_health_check_minutes` | 5 min (0: never) | How often `system.status` asks Plex, in the background, whether it answers. |

**See also:** [Plex synchronization: the rules](../business-logic/plex-synchronization.md) · [Plex in Data safety](../data-safety/plex.md) · [Sync with Plex through an assistant](../ai-and-cli-examples.md#plex)

**[User guide](../user-guide.md)** · Previous: [Tools](tools.md) · Next: [Diagnostics and maintenance](diagnostics-and-maintenance.md)
