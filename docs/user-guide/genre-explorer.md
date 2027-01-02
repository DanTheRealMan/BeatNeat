# The Genre explorer

**[User guide](../user-guide.md)** · Back to: [Analytics](the-desktop-app.md#analytics)

The **Genre explorer** is a tab of Analytics, just to the right of **Quality**. It shows how the genres in your
library changed over the years, how your genre names become families, and how an artist's genres
changed album by album.

It never changes a file, a tag or the database. Every figure is read in the background, so the
window stays responsive while a large library is counted.

## How it is laid out

- **The view bar** at the top: **Over time**, **Flow**, **Family tree**, **Network**, **Artists**,
  **Mood & tempo** and **Owned & played**.
- **The shared choices** on the same bar:
  - **Count**: tracks, albums, artists or plays.
  - **Year**: the original release year, the release's own year, or the year a track joined
    your library. It opens at the **Genre charts' year** setting (Settings > Library and
    scanning > Analytics > Advanced; the original release year unless you change it).
    **Played in** places each play at the year it was played instead (see
    [Played in](#played-in)).
  - **Families** or **Styles**: the ten families, or the styles inside them.
- **The Years row** sets a range for views that use dates (see
  [Choosing years](#choosing-years)).
- **The view**, one at a time, with its own switch where it has one and a **Table** button.
  It fills the height of the window.
- **The selection panel** on the right, ending in **Show N tracks**.

The Analytics filter row (folders, genres, years) applies to every view.

Each view shows the choices it can use. Network always shows styles, so the Families or
Styles switch is hidden there. Your choice returns when you go back to a view that uses
it. Hover or click a temporarily unavailable choice to see why it is disabled.

## Families, colours and patterns

Every genre name in your tags is placed in one of ten families: Rock, Metal, Pop, Electronic,
Hip hop, Soul & R&B, Jazz & blues, Folk & country, Classical, and Latin & world. Names the family
map cannot place count in **Other**.

- Each family has a fixed colour **and** a pattern, the same in every view, legend and table.
- A filter never repaints a family.
- Rock is plain; Other is pale with `/` lines.
- Names and the legend say the family in words too, so colour is never the only cue.

## Selecting tracks

Selecting works the same way in every view.

- **Hover** a mark to see its exact numbers.
- **Click** replaces the previous selection, even if it came from another view. **Ctrl+click**
  (Cmd+click on a Mac) adds or removes a mark. **Esc** clears. The **Clicking a chart** setting doesn't
  change this: it is for the other Analytics charts.
- **Double-click** a mark, or press **Enter** on it, to open its tracks at once. This works in
  every view, also before Show tracks has counted the mark.
- **Show N tracks** opens exactly the selected tracks in Library, with the Analytics filters.
  The count is the number Library will list.
- A very long genre name still counts. If the full name is too long to open in Library,
  you can still open the other genres. **Other** also keeps its count when the list of
  genres it leaves out is too long to open.
- While a chart is read again it is dimmed and greyed, with its table: its old marks can't be
  opened until the new chart shows.
- If the new chart can't be read, a message with **Try again** shows above, and the old chart
  stays greyed, because it was drawn for other choices. The message stays until that chart is
  read, even if another chart finishes reading meanwhile. It goes away when you switch to
  another chart.
- **Try again** repeats what failed. A failed search comes back, with its Try again, when you
  return to One artist. A failed opening goes away when anything changes, such as the chart,
  its mode, the view or the year.
- When the new chart shows, the keyboard focus goes back to it, unless you moved the focus
  elsewhere while it was read.

The selection stays when you switch views. A decade picked in **Grid** shows as its years in
**Streams**. While something is selected, the other marks fade so the selection stands out.
After a change to the library, the selection is counted again, a whole genre picked in
**Every genre** included.

## Choosing years

The **Years** row zooms a view into a range of years. Its strip shows how many tracks each
year holds, by the **Year** choice; the range is the outlined window on it.

- **A taller bar means more tracks.** The heights use a square-root scale, so quiet years stay
  visible beside busy ones. A year far busier than the rest is drawn full height with a small cut
  near its top, so it doesn't flatten the others. Hover a bar to see its year and count.

- **Type a year** in either box and press Enter. The start never passes the end.
- **Drag a handle** at either end of the window, or drag the window to move the whole range.
  A press beside the window moves the nearer end there.
- **With the keyboard,** Tab to a handle. Left and Right move it a year, Page Up and Page Down
  ten, Home and End to the first or last year.
- **All years** shows every year again.
- **In a chart over time,** drag across the years you want. **Esc** (with nothing selected) or a
  double-click on an empty spot goes back one step.

What a range changes:

- **Over time** draws only those years. A decade only partly inside is labelled with the years
  it holds, such as 1975–1979, and its tooltip says so.
- **Flow** shows only the decades the range touches.
- **Family tree**, **Network**, **Artists**, **Mood & tempo**, **Owned & played** and
  **Every name** count only the tracks of those years.
- **Names** always covers your whole library.
- Tracks without a year (by the **Year** choice) are left out. The note under the Years row says
  how many. This holds even for a range covering every year on the strip; **All years** brings
  them back.

Good to know:

- **The Analytics filter's years** narrow the tracks first. The strip then shows only the years
  left, and its note says so.
- **Changing Year** keeps your range's years, within the years that choice has.
- **When the range changes,** the selection keeps the years still inside it and drops the rest.
  Whole genres are dropped too, since their tracks depend on the range. A kept cell becomes the
  same cell of the redrawn chart (a style stays that style); one the chart doesn't draw keeps
  its own genre and takes the new range. Show tracks waits, greyed, until the chart is redrawn.
- **Flow, the wheel, Family tree and Network** grey their chart and table while the new range
  is read.
- **Show N tracks** opens exactly the selected tracks of the range; Library lists the same number.
- The range lasts while the app is open. It starts at all years the next time.

## Played in

**Played in**, the last **Year** choice, places each play at the year it was played, from
Plex's play history. Use it to see what you listened to each year.

- **Count is plays.** Count is greyed while Played in is chosen; hover it to see why.
- **The Years row** shows how many tracks were played each year. A range keeps the plays of
  those years only, even one over every year: plays without a date are in no range.
- **Whose plays** follow the **Whose plays** choice in Owned & played: everyone in your Plex
  Home, or one account.
- **Plays without a date** are not drawn: JRiver and Kodi keep totals only, and your own Plex
  plays from before Plex kept history have no date. The note under the chart says how many.
- **Show N tracks** opens the tracks played in the selected years (of the selected family or
  style). Library lists the same number. So does opening one cell with a double-click or
  Enter, on the chart or its table.
- **When the plays change** (another account, or a new read), the selection is counted again
  on the shown chart. A selection from another view is cleared, and so is one whose chart
  can't be drawn again (the read failed, or you switched to a view without a chart). A
  selection by a track's own year is not touched.

Where it works:

- **Streams**, **Grid**, **Lines** and **Families** draw each year's (or decade's) plays.
- **Owned & played** keeps the plays of the range's years. In **All time** every track you own
  still counts. In **Played in**, only the range's years are drawn, without **No dates**.
- The other views count each track by its own year. Played in is greyed there, with the
  reason, and the view shows every year by your earlier Year choice. Going back to a view over
  time brings Played in and its range back.

When Played in is greyed everywhere:

- **Plex isn't set up**, or its plays have not been read yet. Read them with **Read plays from
  Plex now** in Owned & played.
- **Plex didn't share its play history** at the last read (the account BeatNeat signs in
  with can't see it). Then no play has a date.
- **The plays couldn't be read just now.** The reason names the program, Plex or JRiver.
  Played in and its range come back once the plays can be read again.

A read made elsewhere (by the daily check or the automation server) shows when you switch
views, when Analytics is refreshed, and while Owned & played is open.

Played in lasts while the app is open; the explorer opens at the Genre charts' year setting.

## Over time

- **Streams.** Each family (or style) as a stream over the years; the thicker the stream, the more
  tracks. Names sit inside the streams where they fit. **Share** fills every year to the top, so
  each family's share reads against a straight edge.
- **Grid.** A circle per family and decade; its area is the count. **Each row** scales every row to
  its own largest circle, to compare a small family's decades.
- **Lines.** Each genre's share of every year as a line. Choose the genres to draw in the list
  beside the chart.
- **Families.** One small chart per family, all on the same share scale.
- **Every name.** Every genre in your library as a dot on a log scale, coloured by its depth in the
  genre tree, with the median and the ten largest.

Tracks without a year are not drawn; a note under the chart says how many. With a range of
years, the charts draw only those years (see [Choosing years](#choosing-years)).

When the selection is one family, the panel lists its **largest styles** in what you selected.

- Under **Played in**, each style counts its tracks played in the selected years once, even a
  track played in several of them. Library lists the same number for that style and years.
- A track with two styles of the family counts under both. So the styles can add up to more
  than **Show N tracks**.

## Flow: genres between decades

A sankey of your artists' main genre family, decade by decade.

- Each column is a decade, by the **Year** choice, with how many artists it holds under its name.
- Each bar is a family, as tall as the artists whose main family it was in that decade. An
  artist counts once per decade, under the family most of that decade's tracks belong to.
- A ribbon joins two neighbouring decades. A level ribbon is artists who kept their family; a
  ribbon that crosses is artists who moved. Ribbons fade from the first family's colour to the
  second's.
- **Artists** or **Albums** chooses what a ribbon counts. **All** or **Changes only** shows or
  hides the artists who kept their family, so the moves stand out.
- Hover a bar to see where its artists came from, how many are new that decade and where they
  went. Select a ribbon to see where the first decade's artists went and the largest artists in
  it.
- Small families in a decade are grouped as **Other families**, and the thinnest ribbons are left
  out of the picture. A note under the view says how many; the table lists them all.

## Family tree

**Wheel**, **Tree** and **Names** show how your genres hang together.

### Genre wheel

- Each coloured arc of the rim is a family, its name curved along it.
- Each spoke inside an arc is one of the family's genres, with a dot sized by its tracks. Labels
  turn with their spoke and never overlap.
- When a family has more genres than fit, its smallest share one **+N more** spoke.
- The thin lines across the circle join genres. **Shared tracks** joins genres that are on the
  same tracks; **Related genres** joins those MusicBrainz relates (subgenre of, influenced by,
  fusion of). Lines between the same two families are bundled together, so the strongest
  connections stand out.
- Hover a spoke to see its lines and partners. Click a spoke or a family arc to select its
  tracks. The list beside the wheel names each genre's top artists.

### Taxonomy tree

- The tree starts at your library and branches into families, then their genres, then the top
  artists in each. Every name shows its number of tracks.
- A circle with a plus sign opens to show what is inside; click it again to close it. **Expand
  all** and **Collapse all** open or close everything; the Right and Left arrow keys do the same
  for the focused name.
- **Tidy** draws the tree from left to right. Its rows close up so the tree fits the view. A
  tree too tall even then (say, after **Expand all**) scrolls: use the scroll bar on the right,
  the mouse wheel, a drag, or Page Up and Page Down.
- **Radial** draws it round a circle, like a genre poster. Scroll to zoom, drag to move and use
  **Fit** to see the whole circle.
- Click a name to select its tracks. An artist under **House**, for example, selects only that
  artist's House tracks, not the artist's tracks in other genres.

### Names to families

**Names** shows the family map behind every view.

- Two bars: your genre names and their tracks, by how the map placed them (an exact match, a
  spelling folded, a word in the name, or not in the map yet).
- **Where the placed names go**: each family's styles and names.
- **Largest names not in the family map**: the spellings that still count in Other, largest first.
  Select one to see its tracks.

## Network

- Each circle is a genre, sized by its tracks and coloured by its family. A line joins two
  genres that share tracks; a thicker line means more in common.
- Related genres pull together, so families form clusters, and genres that bridge two families
  sit between them. The same library always gives the same map.
- Hover a circle to see its neighbours; click it to select its tracks.
- Drag to move, scroll to zoom (or `+` and `-`), and **Fit** (or `0`) to see it all again.
  **Find a genre** jumps to one by name; `Enter` selects it.
- The largest genres are drawn (160 by default); the table lists every genre.

## Artists

- **One artist.** Find an artist (suggestions appear as you type). Its albums sit at their release
  years with their covers and titles. The ribbons between albums show how its genres changed from
  one album to the next. Below, every song is a dot in a lane: by genre, family, style, mood,
  tempo or key (**Group songs by**). Song dots keep their family's colour in every grouping.
  After a new range or filter, the artist's chart stays greyed until the new range's artists
  are read; if that fails, it stays greyed under **Try again**. If a search for an artist fails,
  **Try again** searches again.
- **Compare with another artist** shows the two side by side, on one year scale. **Show one** goes
  back to one.
- **Fingerprints** draws your largest artists on one wheel, so their shapes compare at a glance.

Click an album, a ribbon segment, a lane's name or a song to select its tracks.

### Fingerprints

**The wheel.** Seven families share it, Rock at the top, then clockwise Pop, Electronic, Soul, Hip
hop, Jazz and Folk. If your library has none of a family, its most common other family takes the
place.

- Each family has up to three spokes, its most common styles in your library. Spellings such as
  Synth-pop and Synth Pop count together. The spokes stay the same as you filter or change years.
- A spoke's length shows the share of the artist's tracks in that style. It follows the square
  root of the share, on one scale for everyone: 100% reaches the rim, 25% more than halfway.
- The pale sector behind the spokes is the whole family. It also counts songs known only by the
  family's name, such as plain Rock. The arc outside fills with the same share.
- The ring in the middle fills with songs of other genres or none.
- Hover over a spoke, an arc or the ring for its exact share. A song can count on several spokes.

**Find an artist, album or song** searches the whole library in the years and filters chosen. Press
Down to go into the answers and Enter to choose one.

- An artist is pinned first and selected.
- An album gets a fingerprint of its own, from its songs.
- A song pins its artist and outlines the spokes and family of that song.
- Pinned cards stay when you change the sort. Remove one with its **×** button, or with Delete.

**Most like** lists the five artists closest to the one selected. Choose one to select it, or sort
the board by **Most like the selected**. In a narrow window the cards stand below the board, and
the Selection panel names the closest three.

- Likeness is how much of their genres two artists share: half by family, half by style. Styles
  without a spoke count too.
- A song known only by its family's name counts for the family alone. Two such artists are at most
  half alike, and the card says when that is the case.
- An artist with less than a fifth of their songs on the wheel has no score.

**Show more artists** adds to the board. The **Table** has every artist read, with the exact shares.
With only one or two styles in the library you see bars instead of a wheel.

## Mood & tempo

**Mood and tempo** is a map of your library, from slow to fast and from dark to bright. **Key
wheel** shows which songs mix well.

### The map

Every track with a tempo and a measured mood has a place on the map. The stronger the shade, the
more tracks share that place. The line above the map says how many tracks it holds.

- **Across:** **Tempo** or **Energy**. Tempo runs from 70 to 170 BPM, two BPM a column. The first
  and last column also hold the tempos beyond. Measured tempos always lie between 75 and 165 BPM;
  only a BPM tag goes further.
- **Up:** **Bright or dark**, or **Calm or intense**. Energy is the calm to intense reading, so
  with Energy across the map goes by **Bright or dark**. Choosing **Calm or intense** or **Grid**
  brings Tempo back.
- **Dashed lines** mark where calm meets intense, or dark meets bright. The corners say what they
  stand for, such as **Slow and dark**.
- **Dots** mark where each family's tracks centre. Click a dot to select the family's tracks on
  the map. Another map counts other tracks, so changing **Across** or **Up** clears the selection.
- **Mark a style** rings the centre of one style, such as Disco. Type its name above the map.
  Clear the box to take the ring away.

The height covers the moods songs usually have. The outer rows gather the few beyond it.

### The selected box

Drag a box on the map. Beside it you see:

- the tempos and mood of the box, and its tracks and artists
- the years the middle half of its tracks is from, as **mostly 1977 to 1987**
- **Families in the box**, each with its share. Choose one to select only its tracks in the box.
  Choose it again for the whole box.
- **Moods most often read here.** A song gets a mood word when its energy and its brightness are
  both clear. The others count as **No clear mood**.

The Selection panel adds the largest styles. **Show tracks** opens exactly those songs, so a box
around a corner is a ready-made mix. In a narrow window the card is below the map, and the
Selection panel names the families and moods too.

**With the keyboard,** the arrow keys move one field at a time. Each step gives its tempo, mood
and count. Press Space to start a box, then Space or Enter to finish it. Escape cancels. Home
reaches the first family dot. Use Ctrl with an arrow to move between dots.

**Grid** groups mood tags and readings by tempo band and names the largest family in each field.
It opens first if the map has no tracks, and a line says what is missing. Measure the mood under
**Tools > Files and sound > Mood** and the tempo under **Tools > Files and sound > BPM and key**. Tracks without a tempo show with
**Energy** across.

### The key wheel

- **Key wheel.** Major keys surround their relative minors on the circle of fifths. Each ring
  goes from under 90 BPM to 90–119, 120–149 and 150 BPM or more. Choose **Key names** or
  **Wheel numbers** such as **8A**. Stronger shading means more tracks. The patterned chip
  identifies the largest family.
- Select a key and tempo band to see, beside the wheel:
  - how many tracks it has, and the key's wheel number
  - every tempo in that key, with the selected band marked; the first and last bar also hold the
    tempos beyond them
  - the keys that mix well with it at the same tempo: its two neighbours and its relative major or
    minor, each with the reason and its tracks. Choose one to select it. Dashed outlines mark
    them on the wheel.
- The wheel and **Table** open the same tracks, including equivalent tags such as Am and 8A. The
  note counts missing tempos, missing keys and unreadable keys separately.

### Where tempos and keys come from

A track's BPM and key tags come first. When a file has no tag, the boards use the tempo and
key measured from its audio, and the note says how many tracks that is. To measure the whole
Library a few hours each night, see
[Mood, tempo and key overnight](tools.md#mood-tempo-and-key-overnight).

## Owned & played

Owned & played sets what you own against what you play, in two figures side by side. In a
narrow window the second one is below the first.

**The lines** join each family's share of the tracks you own to its share of the plays. A line
that climbs is a family you play more than you own. Thicker lines mark the families that gain a
percentage point or more. Small shares get extra room, so their lines can be told apart. Point at
a line for its numbers.

**When the music you play was released** has a row for each family and a field for each original
release year. A remaster from 2011 can therefore appear under 1973.

- Choose **Owned** or **Played** to shade the fields by tracks or by plays. The legend gives the
  amounts behind each shade. They follow your library, so a few plays per year show up too.
- **Most played** above the fields marks the shortest run of years that holds at least a third
  of the plays.
- A few stray early years share one field, such as **Before 1950**. **No year** stands apart.
- Point at a field for the tracks owned, the songs played at least once, the plays and the most
  played artists.
- With **Styles**, the rows are your 24 largest styles. The lines keep the families.

**Select years.** Drag across the fields of a row. From the keyboard, hold Shift and press Left,
Right, Home or End. Escape cancels a drag. The Selection panel gives the same counts for the
whole range.

- With **Played** chosen, **Show tracks** opens the songs of those years you played at least
  once. With **Owned** it opens all of them. Switching keeps the years and turns the selection
  into the other.
- If you played none of those songs, it opens the ones you own.
- Ctrl+click or Ctrl+drag adds more years. A song in two selected families counts once.

**Table** lists the shares. Choose **Release years** above it for the counts of every year. The
exported file has the rows of the table you chose.

Use **All time** or **Last 12 months** to choose which plays count. The shorter period starts at
local midnight a year ago. It leaves undated plays out and reports them separately. The note,
table and exported rows include the period. Changing it updates selected play counts too.

Choose **Played in** from **Year** to see one bar per year played, beneath **You own**.
These bars take the place of the two figures, because they count the years played.
With **All time** and **All years**, the **No dates** bar shows plays without a known year. A selected year range
shows the plays in those years. When dated plays are unavailable, Owned & played still
offers the track comparison and undated plays.

Choose a family's part of a year's bar to select the tracks played that year. Its part of
**No dates** selects tracks with undated plays. Its part of **You own** selects every track
in the family. The table's cells select the same tracks.

With **Original**, **Release** or **Added**, the range keeps tracks from those years.
The play period controls which of those tracks' plays count.

### Where the plays come from

- **Plex.** BeatNeat reads your whole Plex music library: each track's play count and
  rating, Plex's play history and the accounts of your Plex Home. Plex is only read, never
  changed. The Library's Plex filter and a track's details use the same read.
  - If the copy of those plays on this computer can't be read just now, BeatNeat says so:
    "Plex's plays couldn't be read just now." in Owned & played and in a track's details. The
    Library's Plex filter lists nothing and says why, rather than showing no matches, and
    Export says "Export failed: Plex's plays couldn't be read just now."
  - If that copy is damaged (not just busy), see "If the copy is damaged" below.
- **JRiver Media Center and Kodi**, when they are on in Settings (Plex and media servers > Other
  media servers): their daily copy of ratings and plays, for the files in their mapped folders.

A Plex play counts for the Library track at the same place on disk, through the folder mapping
in Settings > Plex and media servers > Connection (Windows music root and Plex server root). It
still counts after BeatNeat changes the track's tags.

### How fresh Plex's plays are

- BeatNeat reads them a little after it starts when the last read is more than a day old,
  and again every day while it runs. The automation server does the same; only one of them
  reads at a time.
- A read publishes only when it finished. If Plex stops answering partway, the last complete
  read stays, and the next read starts again from it.
- While Owned & played is open, it notices a read the automation server or the daily check
  made, and shows the new plays.
- **Read plays from Plex now** reads them at once. The line beside it says when they were last
  read, for example "Plex plays read 3 h ago". When the plays BeatNeat keeps can't be read
  just now, the line and the chart's note say so, rather than that no plays were read.
- When a read of the plays fails, the Owned & played chart, its table and
  the Played in range are hidden. One line names the program that failed, Plex or JRiver.
- They come back by themselves once the plays can be read. BeatNeat checks every half
  minute, whichever view is open.
- A bar whose plays can't be read doesn't open an empty list. A message says so, with
  **Try again**. Once the plays can be read, the message goes and you can open the bar again.
- A read of a large library takes a few minutes and runs in the background.
- Each read lists the last 30 days of Plex's history again and adds the plays it hasn't seen.
  After more than 30 days without a read, it also fills the gap.
- A read only adds plays. It never drops one because Plex left it out: Plex can leave a play
  out while its history changes, even on reads in a row.
- So a play you delete in Plex stays counted until you choose **Read all plays again**.
- **Read all plays again** reads Plex's whole history twice, one read after the other. It
  replaces the plays read so far only when both reads were complete and listed the same plays.
  Otherwise it keeps them, and the line beside the button says why. Choose it when nothing is
  playing in your Plex Home.
- **Pause** lets the current page finish and keeps the published plays available. The pause
  survives restarting BeatNeat. **Continue** starts from the first page so the next result
  still comes from two complete lists.
- **Cancel** asks before ending a running or paused read. **Keep reading** is the default
  answer. The published plays stay.
- When the automation server runs a full read, the desktop names the server and sends
  **Pause**, **Continue** and confirmed **Cancel** to it. The line and button tooltips explain
  why a new read must wait. A terminal call from another process identifies the reader and
  tells you where to send its controls.
- For an automation call that used Played by year, use `analytics.genres.owned_played` and set
  `basis` to `played`. The retired HTTP route returns 410 with the replacement's name.
- The nightly schedule leaves a paused full re-read waiting for **Continue** or **Cancel**.
- A read is complete only when Plex says how many plays its history holds and sends them all.
- Unless Plex says BeatNeat signs in as the server owner, it drops only the plays of
  listeners the reads showed. So a sign-in that sees only its own plays never drops anyone
  else's.
- BeatNeat also reads all plays again on its own, early in the morning (between 02:00 and
  06:30): every month by default. **Settings > Library and scanning > Analytics >
  Read all Plex plays again** chooses every week, every month or only when you choose it.
- Only the program that writes to the library runs it: the desktop app or the automation
  server. If it can't run because Plex doesn't answer, or the two reads differ, it tries again
  the next night.
- Some servers never let it finish: Plex doesn't say how many plays its history holds, sends a
  play without its id, or keeps its history to itself. Then it waits a week or a month (as the
  setting says) before it tries again, and the line beside the button says it can't finish on
  this server, and why.
- A passing problem tries again the next night: Plex refuses the second read after sharing
  the first (its sign-in changed, or Plex restarted), or a page of its history doesn't hold the
  plays it names.
- The line beside the button says when the last full re-read was, what came of it (the
  plays replaced, or kept and why), and when the next one runs.
- A read with a history row BeatNeat can't make sense of still adds the plays it can read.
- If Plex's history changes while it is read, BeatNeat reads it again. If it keeps changing,
  the read stops and the last complete read stays.
- Every read says how it ended. If the copy of the plays on this computer can't be read, the
  line says "The last read failed: The Plex plays cache couldn't be read." The daily read keeps
  trying, once an hour at most. Once the copy reads again, that failure is no longer shown.
- A Plex track with several files counts once, on its first file. Several Plex tracks on one
  file add up on that file. The charts, the Library's Plex filter and a track's details count
  the same way.

### Moving or backing up the plays

BeatNeat keeps plays that Plex may no longer list. It saves them in `plex-plays-v1.sqlite3`
beside the library database. When you first open an earlier library, BeatNeat checks a copy
of its saved plays and leaves the original in the old cache folder. You can still open the
library if that file is missing or damaged.

If the computer stops during that first copy, open BeatNeat again. It checks the temporary
file it recorded, removes only a copy it can verify and tries again if the library still
needs the plays.

The regular database backup and restore cover only the library database. Restoring that
database leaves the plays file as it is.

### If the copy is damaged

- A damaged copy (not just one another program is using) is set aside, never deleted.
- The next read renames it in the same folder, as `plex-plays-v1.sqlite3.damaged-` followed by
  the date and time (UTC), so you can keep it or delete it yourself. The cache prune never
  removes it.
- Only a copy still damaged is set aside: BeatNeat reads it again just before. If the
  desktop app and the automation server both met it, the second never moves the new copy the
  first one built.
- Owned & played then says "The Plex plays cache was damaged, so it was set aside. Plex's
  plays will be read again at the next read."
- The read after it builds a new copy from Plex: the daily check does it within the hour, or
  choose **Read plays from Plex now**.
- If the copy can't be moved (another program holds it), it stays as it is, and the next read
  tries again.

### Whose plays

- **Whose plays** chooses between **Everyone** in your Plex Home and one account.
- Everyone adds up each account's plays. Plex started keeping its history at some point, so
  plays from before then count only for your own account: Plex keeps your own play counts for
  all time.
- "Your own account" is the one BeatNeat signs in to Plex with. When Plex says that sign-in is
  the server owner's, and the server says it is signed in to Plex, it is the owner's account.
  Any other answer says nothing either way.
- Otherwise BeatNeat finds it from the plays, and only when nothing contradicts them and
  every row of Plex's history could be read. One
  account's latest plays must fall on your play counts' last played times on at least three
  tracks. No other account may match any track. That account may not have played a track later
  than its last played time, or one Plex shows you never played.
- When it can't tell, no account is yours. Everyone then counts the larger of a track's play
  count and its plays in the history, so no play counts twice; one account counts its history
  plays only.
- The note under the chart says whose plays it counts.
- **Every plays figure** in the explorer follows this choice: Played in, and Count = Plays on
  Streams, Grid, Lines and Families. Choosing another account changes them all together.
- The **Whose Plex plays** setting (Settings > Library and scanning > Analytics >
  Genres over time) chooses whose plays the charts count when they open. Empty means everyone.
- JRiver's and Kodi's plays are not per account, so they always count.

### How the programs combine

The note, the tooltips and the table name each program's plays. The **Plays** setting (in the
same place) says whether they add up, take the highest, or stay per program.

Played in can only place a play that has a date:

- Plex's history gives each play its date.
- JRiver and Kodi keep totals only, and your own Plex plays from before Plex kept history have
  no date. These plays are shown under **No dates**, never spread across the years.

## Tables and export

- **Table** shows the view's figures as a table: every header sorts, and a family's name wears its
  colour and pattern chip. Selecting cells selects their marks. The table lists every figure,
  including the small ones a picture folds or leaves out.
- **Keyboard.** `Tab` reaches the view; the arrow keys move from mark to mark and show each one's
  numbers; `Space` selects the focused mark.
- **Export** (in the Analytics filter row) saves the view as CSV or PNG.
