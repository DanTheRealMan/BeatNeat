"""The checklist page beside the start file: what to try in each tool, and what should happen.

One page without anything from the internet. Ticks and notes stay in the browser (its storage for
this file); **Copy my notes** puts them on the clipboard, and the page prints with them.
"""

# ruff: noqa: RUF001  (one invented artist is written in Cyrillic, on purpose)
from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Final


@dataclass(frozen=True, slots=True)
class Tool:
    """One page to try: what is in the demo for it, and pairs of "do this", "this happens".

    ``keys`` are the tools it covers, by their names in ``beatneat.ui.tool_catalog``.
    """

    key: str
    name: str
    group: str
    keys: tuple[str, ...]
    about: str
    steps: tuple[tuple[str, str], ...]


PLEX: Final = "Plex and media servers"
TAGS: Final = "Tags and names"
AUDIO: Final = "Audio files"
FIRST: Final = "The Tools page"

# What this copy has that the one before it had not, for a person who tried that one already. Each
# line names the tool to try. Rewrite it for each new copy.
SINCE: Final = "24 December"
NEW: Final = (
    (
        "Undo after a restart",
        "Folder artwork, Files named as another format, Write a cover and Plex artist items keep "
        "their Undo in Activity, also after you close BeatNeat. Before, only the tool's page had "
        "it, until you opened another tool.",
    ),
    (
        "Media servers",
        "The five tools for Kodi, JRiver and the others are one tool now, with a tab for each "
        "server. Their old names still find it.",
    ),
    (
        "Kodi, clean library",
        "Nothing is ticked at the start, and every song that goes is named. Songs on a drive that "
        "is off are never offered. Activity can be read afterwards; before, it couldn't.",
    ),
    (
        "Activity",
        "It lists every change in Kodi, JRiver and Plex playlists, with its Undo or “No Undo”.",
    ),
    (
        "Format conversion",
        "A CD song that becomes Opus keeps its treble. Before, everything above 12 kHz was cut "
        "off. Undo never takes away the last file of a song, and a full disk or a drive that drops "
        "out no longer leaves a song without its original.",
    ),
    (
        "Duplicates",
        "A FLAC that BeatNeat made from an MP3 counts as an MP3. When only the missing treble "
        "would decide between two copies, BeatNeat waits for your choice.",
    ),
    (
        "Research",
        "It goes on past a song it can't research, and names that song.",
    ),
    (
        "Every check",
        "It says what it could not look at, and never that all is well before it looked at "
        "everything.",
    ),
    (
        "Reading",
        "Narrow windows keep every word. A column heading that is cut off shows its whole text "
        "when the pointer rests on it. “1 track” is no longer “1 tracks”.",
    ),
    (
        "The start",
        "“Set up BeatNeat” no longer opens in the trial.",
    ),
)

TOOLS: Final = (
    Tool(
        "tools-page",
        "Tools and Library check-up",
        FIRST,
        (),
        "The list of all tools, and the page that says which of them found something.",
        (
            (
                "Open Tools. Look for the tools that need you.",
                "The tools that found something stand out and say how many.",
            ),
            (
                "Open the Library check-up and choose Check again.",
                "It ends in seconds. Among others it finds tracks without a genre, one album "
                "with a small cover and one track research could not place.",
            ),
            (
                "From one finding, open its tool, then go back.",
                "The right tool opens. Back brings you to where you were.",
            ),
            (
                "Press Ctrl+K and type “comment”.",
                "The tool for copied comments is found. Enter opens it.",
            ),
        ),
    ),
    Tool(
        "plex-sync",
        "Sync to Plex",
        PLEX,
        ("plex_sync",),
        "Plex shows some songs wrongly. It has not seen one song yet.",
        (
            (
                "The first time, press Test & Discover on the page.",
                "The made-up Plex answers. Then you can choose what to compare. After the next "
                "start it doesn't ask again.",
            ),
            (
                "Compare the whole library, or the folder Quiet Lighthouse.",
                "The four songs of “Beam” differ: a title, an artist, a date, and no cover in "
                "Plex. Each difference shows the file's value beside Plex's.",
            ),
            (
                "Look for “Thaw” by Søren Halvik.",
                "It is shown as not in Plex yet.",
            ),
            (
                "Untick one song, update Plex, and read the question before you confirm.",
                "The question lists exactly what changes in Plex. Your files don't change.",
            ),
            (
                "Compare again.",
                "The updated songs match now. The song you left out still differs.",
            ),
        ),
    ),
    Tool(
        "plex-artists",
        "Plex artist items",
        PLEX,
        ("plex_artists",),
        "Plex has one artist under a wrong name, one under a misspelled name and one twice.",
        (
            (
                "Check.",
                "It finds “Salt March Quartet” (the files say Saltmarsh Choir), “Dj Paper Clip” "
                "(DJ Paperclip) and Juniper Vale twice. The Velvet Anchors and Velvet Anchors "
                "wait until their files agree.",
            ),
            (
                "Repair the misspelled name.",
                "Plex shows DJ Paperclip.",
            ),
            (
                "Close BeatNeat, open it again and undo that repair in Activity.",
                "The old name is back.",
            ),
            (
                "Merge the two Juniper Vale entries.",
                "Before you confirm it is clear that a merge has no Undo. One entry is left, "
                "with all albums.",
            ),
        ),
    ),
    Tool(
        "plex-albums",
        "Duplicate albums",
        PLEX,
        ("album_duplicates",),
        "Two albums are listed twice in Plex.",
        (
            (
                "Check.",
                "“Paper Lanterns” and “Northern Shore” are found, each split in two entries.",
            ),
            (
                "Select one and read why it is a duplicate.",
                "The reason and the songs of both entries are easy to understand.",
            ),
            (
                "Merge one of them.",
                "Before you confirm it is clear that this has no Undo. A new check no longer "
                "lists the album.",
            ),
        ),
    ),
    Tool(
        "playlists",
        "Playlists",
        PLEX,
        ("playlists",),
        "“Evening mix” holds two songs twice, “Kitchen songs” one. For Build, some songs have "
        "moods, and all have a year and a genre.",
        (
            (
                "Open “Evening mix” and turn on Remove repeats.",
                "You see the order now and after. Two songs leave: 7 entries become 5.",
            ),
            (
                "Turn on Shuffle and Spread, and tick one song to keep it at its number.",
                "The new order follows each switch. The ticked song stays where it is.",
            ),
            (
                "Apply.",
                "The question names the songs that leave. Nothing changes before you say yes.",
            ),
            (
                "Undo.",
                "All 7 entries are back in the old order.",
            ),
            (
                "Choose Build. Make a recipe with the decade 2010s and add the genre Ambient.",
                "About 50 songs are listed before anything is created. With the genre there "
                "are fewer.",
            ),
            (
                "Create that playlist, then undo it.",
                "The playlist is made and goes again. The recipe stays.",
            ),
        ),
    ),
    Tool(
        "plex-sidecars",
        "Plex music sidecars",
        PLEX,
        ("plex_sidecars",),
        "Small text files beside the music that tell Plex about an artist or album.",
        (
            (
                "Select one song of “Beam” in Library, then open the tool.",
                "The page works on that song.",
            ),
            (
                "Preview an album sidecar and write it.",
                "You see the whole text first. The file album.nfo then lies in the album's folder.",
            ),
            (
                "Undo.",
                "The file is gone.",
            ),
        ),
    ),
    Tool(
        "media-servers",
        "Media servers",
        PLEX,
        (
            "media_servers",
            "kodi_library",
            "kodi_album_covers",
            "kodi_playlists",
            "jriver_playlists",
        ),
        "Made-up Kodi, JRiver and Jellyfin servers. They still know files that were renamed or "
        "removed. (Before 0.9.9 these are five tools: Other media servers, Kodi library, Kodi "
        "album covers, Kodi playlists, JRiver playlists.)",
        (
            (
                "Kodi, playlists: check, then repair.",
                "“Slow evening” names three songs of “Second Pot” by their old file names. "
                "The repair gives them the new ones, and Undo takes it back.",
            ),
            (
                "Kodi, album covers: check, then save.",
                "One new cover for “Glasshouse”. Undo removes the file again.",
            ),
            (
                "Kodi, clean library: check.",
                "Clean stops. Kodi lists 3 possible renames and 5 missing files. Scan first.",
            ),
            (
                "JRiver, playlists: check, repair, undo.",
                "In “Garage” one place goes from a removed copy to the kept copy, and back.",
            ),
            (
                "After any change to a file, refresh the servers.",
                "The page says which servers accepted it.",
            ),
        ),
    ),
    Tool(
        "artist-names",
        "Artist names",
        TAGS,
        ("artist_names",),
        "One artist in two spellings, one with and without ø, one in two alphabets.",
        (
            (
                "Check.",
                "Velvet Anchors / The Velvet Anchors is ready. Soren / Søren Halvik asks you to "
                "look first.",
            ),
            (
                "Make The Velvet Anchors one name.",
                "Four songs change. Before you confirm you see each old and new value.",
            ),
            (
                "Undo.",
                "The four songs have their old names back.",
            ),
            (
                "Look up names in your alphabet, then check again.",
                "Вера Лунёва is offered as Vera Luneva.",
            ),
            (
                "Choose the other spelling for Søren Halvik.",
                "Your choice is used in the preview.",
            ),
        ),
    ),
    Tool(
        "release-ids",
        "Release IDs",
        TAGS,
        ("release_ids",),
        "Four songs of “Slow Orchard” still carry the MusicBrainz numbers of another album.",
        (
            (
                "Check.",
                "4 to repair, the others are right.",
            ),
            (
                "Untick one song and repair the other three.",
                "The button counts your ticks. The question names each change.",
            ),
            (
                "Undo.",
                "The check finds 4 again.",
            ),
        ),
    ),
    Tool(
        "credits",
        "Credits",
        TAGS,
        ("credits",),
        "Two songs of “Ember Tides” lost producers, an engineer and a mixer in an earlier write.",
        (
            (
                "Check and select a song.",
                "You see which people were lost and where they come back from.",
            ),
            (
                "Repair both songs.",
                "A new check finds nothing to repair.",
            ),
            (
                "Undo.",
                "The two songs are found again.",
            ),
        ),
    ),
    Tool(
        "copied-comments",
        "Copied comments (before: Comment frames)",
        TAGS,
        ("comment_frames",),
        "Two songs of “Brass Monkeys” carry a comment that an earlier write copied.",
        (
            (
                "Check.",
                "Two songs, with the comment that goes.",
            ),
            (
                "Remove the copies, then undo.",
                "Both ways work, and the page says what was done.",
            ),
        ),
    ),
    Tool(
        "genres",
        "Genres",
        TAGS,
        ("genres",),
        "Some songs have no genre, one has “Other” and one a genre in an odd spelling.",
        (
            (
                "Check.",
                "BeatNeat suggests a genre for 4 of 7 songs and shows where it came from.",
            ),
            (
                "Look at the other three songs.",
                "Check why each song was left out.",
            ),
            (
                "Write the four, then undo.",
                "Both ways work.",
            ),
        ),
    ),
    Tool(
        "research",
        "Research",
        TAGS,
        ("research",),
        "Two songs in “Mixed bag” nobody has placed: “hay loft” and “Track 07”.",
        (
            (
                "Select both in Library and research them.",
                "You see how many are done while it runs.",
            ),
            (
                "Run Deep research on what is left.",
                "“hay loft” gets a proposal (Juniper Vale, album “Weathervane”). “Track 07” stays "
                "unknown, and the page says so.",
            ),
            (
                "Open the proposal in Review.",
                "Review shows exactly that song.",
            ),
        ),
    ),
    Tool(
        "missing-albums",
        "Missing albums",
        TAGS,
        ("missing_albums",),
        "The made-up MusicBrainz knows more by Marlow Finchley than you have.",
        (
            (
                "Look for Marlow Finchley.",
                "“Tin Weather” and “Harbor Notes” are missing.",
            ),
            (
                "Add live albums to the kinds.",
                "“Live at the Old Mill” joins the list.",
            ),
            (
                "Export the list.",
                "The file is saved. It has to go into a folder of the trial, for example its "
                "Documents.",
            ),
        ),
    ),
    Tool(
        "lost-approvals",
        "Give back lost approvals (before: Approvals put back by a failed Apply)",
        TAGS,
        ("rolled_back_approvals",),
        "An Apply of three songs stopped at the last one and put the other two back.",
        (
            (
                "Check.",
                "Two songs of “Harvest Letters”, with what you had approved.",
            ),
            (
                "Give them back.",
                "Both are approved in Review again. No file changes.",
            ),
            (
                "Undo.",
                "The tool finds the two again.",
            ),
        ),
    ),
    Tool(
        "musicbrainz-check",
        "Check matched tracks against MusicBrainz",
        TAGS,
        ("musicbrainz_recheck",),
        "Since your songs were matched, the made-up MusicBrainz corrected two titles.",
        (
            (
                "Run the check.",
                "Two proposals for “Undertow” wait in Review: “Dry Dock” and “The Long Pier”.",
            ),
            (
                "Pause and continue while it runs.",
                "It goes on where it stopped. (It is quick: click soon.)",
            ),
            (
                "Open them in Review.",
                "Review shows exactly those two.",
            ),
        ),
    ),
    Tool(
        "folder-artwork",
        "Folder artwork",
        TAGS,
        ("folder_art",),
        "Three folders hold a picture. In “Mixed bag” it lies between songs of several albums.",
        (
            (
                "Check.",
                "“The Tin Whistle Year” waits for you: its picture is in the folder, but not in "
                "its three songs. “Mixed bag” is shared by several albums. The third is fine.",
            ),
            (
                "Choose “Use it” for “The Tin Whistle Year” and write the cover.",
                "Its three songs have the picture.",
            ),
            (
                "Close BeatNeat, open it again and undo that in Activity.",
                "The three songs have no cover again.",
            ),
            (
                "For “Mixed bag”, choose “Move the shared image to recovery”.",
                "It is no longer in the folder.",
            ),
            (
                "Undo that.",
                "The picture is in the folder again.",
            ),
        ),
    ),
    Tool(
        "write-cover",
        "Write a cover",
        TAGS,
        ("cover_only",),
        "“Steam and Sugar” has a tiny cover, “The Tin Whistle Year” and “Slow Parade” have none.",
        (
            (
                "Select “Steam and Sugar” in Library and open the tool.",
                "You see the cover now and the new one side by side, with their sizes.",
            ),
            (
                "Write the new cover.",
                "Library and Albums show it.",
            ),
            (
                "Close BeatNeat, open it again and undo that in Activity.",
                "The tiny cover is back.",
            ),
            (
                "Do the same for an album without a cover.",
                "It is clear that there was none.",
            ),
        ),
    ),
    Tool(
        "cover-facts",
        "Read cover facts",
        TAGS,
        ("cover_facts",),
        "For 34 songs the size of the cover is not known yet. None of them is an MP3.",
        (
            (
                "Run it for what is missing.",
                "The page counts up to 34 and says that it changes nothing.",
            ),
            (
                "Look at the result, then at Albums.",
                "Small, mixed and missing covers are named. “Second Pot” has two different "
                "pictures.",
            ),
        ),
    ),
    Tool(
        "decode-check",
        "Full decode check",
        AUDIO,
        ("decode_verify",),
        "Eight files are broken inside: two in “Mixed bag / Damaged” and six in “Workshop”.",
        (
            (
                "Check the whole library.",
                "It takes less than a minute. Eight files are damaged, among them “Scratched "
                "record” and “Broken tape”. The others are fine.",
            ),
            (
                "Select a damaged file.",
                "The page says in plain words what is wrong with it.",
            ),
            (
                "Run it again for what is not checked yet.",
                "Nothing is left to check.",
            ),
        ),
    ),
    Tool(
        "wrong-names",
        "Files named as another format",
        AUDIO,
        ("content_mismatch",),
        "Files whose name ends in .mp3 but that hold something else.",
        (
            (
                "Check.",
                "Two files to rename, one FLAC and one AAC. The WAV files are what their names "
                "say and get a hint only.",
            ),
            (
                "Rename the two.",
                "Their names end in .flac and .m4a. The sound is the same.",
            ),
            (
                "Close BeatNeat, open it again and undo that in Activity.",
                "The old names are back.",
            ),
        ),
    ),
    Tool(
        "repair-files",
        "Repair files",
        AUDIO,
        ("repair_files", "final_frames", "duration_header", "flac_rebuild", "mp4_container"),
        "Ten songs in the folder “Workshop / Repairs”. Seven are damaged, each in its own way; the "
        "title says how. (Before 0.9.10 these are four tools: Repair final frames, Repair MP3 "
        "duration headers, Repair FLAC files, Repair MP4 containers.)",
        (
            (
                "Check the folder “Repairs”.",
                "Seven songs need a repair. “Needs two repairs” is one line with both. The three "
                "healthy songs are not offered.",
            ),
            (
                "Look at “Checksum of other sound”.",
                "The page says that sound may be lost here and asks for your choice. The song is "
                "not ticked for you.",
            ),
            (
                "Repair a few songs, “Needs two repairs” among them.",
                "The page says for each song what was repaired. The songs play as before.",
            ),
            (
                "Check the folder again.",
                "The repaired songs need nothing any more.",
            ),
            (
                "Undo.",
                "The songs are damaged as before, and the check finds them again.",
            ),
        ),
    ),
    Tool(
        "integrity-check",
        "Integrity check",
        AUDIO,
        ("integrity", "integrity_recheck"),
        "Looks for damage in the whole library or a part of it. Three M4A songs were last checked "
        "by an older BeatNeat. (Before 0.9.10: Integrity audit, and Check files again.)",
        (
            (
                "Check the folder “Workshop / Repairs”.",
                "Five songs are damaged, two need a look and three are fine. The page says why in "
                "plain words.",
            ),
            (
                "Select a damaged song.",
                "It is clear what you can do about it, and which tool does it.",
            ),
            (
                "Check the songs that an older version checked.",
                "Three songs: “Slow Parade” by The Brass Tortoise. Then none are left.",
            ),
            (
                "Check the whole library, pause, and continue.",
                "It goes on where it stopped. No file changes.",
            ),
        ),
    ),
    Tool(
        "changed-files",
        "Files that changed by themselves",
        AUDIO,
        ("changed_files",),
        "BeatNeat remembered all songs. Then a few changed while it was closed, most of them in "
        "“Workshop / Changed overnight”.",
        (
            (
                "Check.",
                "“Other bytes, same date” and “Scratched in the library” changed by themselves: "
                "their size and date stayed the same. They come first.",
            ),
            (
                "Look at “Half of it left” and “Other sound saved”.",
                "They need a look: their sound changed when a program saved them. “Title changed "
                "elsewhere” is only a change of tags, and “Nothing happened” is not listed.",
            ),
            (
                "Accept one of them as it is.",
                "It leaves the list, and a new check does not bring it back.",
            ),
            (
                "Undo that.",
                "The song is listed again. (Undo is new in 0.9.10.)",
            ),
        ),
    ),
    Tool(
        "backup-copies",
        "Compare with backup copies",
        AUDIO,
        ("backup_compare",),
        "The folder “Backup drive” is an older copy of your music. A few songs are missing in the "
        "library now, a few are not the same.",
        (
            (
                "Compare.",
                "The page answers first: is anything missing? “Lost album” lacks its three songs, "
                "“Gone from the library” is gone and “Empty in the library” is empty.",
            ),
            (
                "Look at “Better in the backup” and “Poorer in the backup”.",
                "Both differ from the backup. “Same in both” is not listed.",
            ),
            (
                "Look at the songs BeatNeat replaced by a better copy.",
                "Five copies of “Paper Lanterns” by Marlow Finchley. BeatNeat can bring them back.",
            ),
            (
                "Bring one back.",
                "The question names the file. Afterwards the song is in the library.",
            ),
            (
                "Undo that.",
                "The song is gone from the library again. (Undo is new in 0.9.10.)",
            ),
        ),
    ),
    Tool(
        "audio-leveling",
        "Audio leveling",
        AUDIO,
        ("audio_leveling",),
        "Six songs in “Workshop / Loud and quiet”, from a whisper to very loud. Mind your ears and "
        "start with the volume low.",
        (
            (
                "Measure the folder “Loud and quiet”.",
                "“Just Right” needs only a small change. “Whisper” is the quietest song and “Brick "
                "Wall” the loudest.",
            ),
            (
                "Choose loudness tags and look at what would change.",
                "You see for each song how much louder or quieter it gets. The sound itself is not "
                "touched.",
            ),
            (
                "Write them, then undo.",
                "Both ways work, for all songs or for one.",
            ),
            (
                "Choose to change the sound without loss and write.",
                "MP3 and M4A songs play louder or quieter in every player. The page says why the "
                "FLAC is left out.",
            ),
            (
                "Undo.",
                "The songs are as loud as before.",
            ),
        ),
    ),
    Tool(
        "tempo-key",
        "BPM and key",
        AUDIO,
        ("tempo_key",),
        "Ten songs in “Workshop / Tempo and mood” with a steady beat and a clear key.",
        (
            (
                "Measure the folder “Tempo and mood”.",
                "“Market Morning” has 128 BPM and G major, “Last Train Out” 134 and E minor, “Rain "
                "on Slate” 96 and A minor.",
            ),
            (
                "Look at “One Long Breath”.",
                "It has no beat, so the page shows a key only.",
            ),
            (
                "Untick one song and write the others.",
                "The button counts your ticks. The values are in the songs' tags.",
            ),
            (
                "Undo.",
                "The songs have no BPM and key again.",
            ),
        ),
    ),
    Tool(
        "mood",
        "Mood",
        AUDIO,
        ("mood",),
        "The same ten songs, two for each mood. The program that hears moods is too big for the "
        "trial, so the values are made up from tempo and key: judge the page, not the moods.",
        (
            (
                "Measure the folder “Tempo and mood”.",
                "Two songs each are Upbeat, Tense, Calm and Melancholy. For two the page says "
                "that it is not sure.",
            ),
            (
                "Look at the songs on the mood map, and in the list.",
                "Fast and glad songs lie apart from slow and sad ones. The page remembers which "
                "view you chose. (The map is new in 0.9.10.)",
            ),
            (
                "Write the moods of several songs.",
                "The question lists each song with its mood.",
            ),
            (
                "Undo.",
                "The songs have no mood again.",
            ),
        ),
    ),
    Tool(
        "trim",
        "Trim song starts and ends",
        AUDIO,
        ("audio_trim",),
        "Nine songs in “Workshop / Long starts and ends”, and one song from the radio with the end "
        "of another song before it.",
        (
            (
                "Look through the whole library.",
                "Eight songs are found. For four the page is sure, for “Hissing end” likely. “Two "
                "clicks at the end”, “Humming end” and the radio song are for you to check.",
            ),
            (
                "Listen to a cut, and move it a little.",
                "You hear the place where the song would start or end, and it follows your change.",
            ),
            (
                "Go through the songs with the keys: T to trim, N to keep, S to skip, J and K for "
                "the next and the previous one.",
                "Each key does what it says. (The keys are new in 0.9.10.)",
            ),
            (
                "Look for “A Minute of Silence” and “Starts and ends at once”.",
                "Neither is offered: the silence belongs to the first, and the other has none.",
            ),
            (
                "Trim the songs you marked.",
                "The songs are shorter. Tags and covers are still there.",
            ),
            (
                "Undo.",
                "The songs have their full length again.",
            ),
        ),
    ),
    Tool(
        "workshop",
        "Sound workshop",
        AUDIO,
        ("sound_workshop",),
        "One song in the Formats folder.",
        (
            (
                "Choose a song and check it before making a copy.",
                "The page shows the song and the proposed output. The original stays in place.",
            ),
            ("Go back without confirming.", "No copy was made."),
        ),
    ),
    Tool(
        "split-albums",
        "Split albums into songs",
        AUDIO,
        ("split_album",),
        "The copy has no album in one long file yet. This only tries the search and the reason. "
        "For more, put a FLAC or WAV of a whole album with its cue sheet into a folder of the "
        "copy, and scan that folder.",
        (
            (
                "Look for albums in the whole library.",
                "“0 albums can be split”, and no list.",
            ),
            (
                "Choose the file “Wave” in “Workshop / Formats”.",
                "The page says that no cue sheet is beside the file and none is inside it. The "
                "button to split stays off.",
            ),
        ),
    ),
    Tool(
        "convert",
        "Format conversion",
        AUDIO,
        ("lossless",),
        "One song in each of seven formats, in “Workshop / Formats”.",
        (
            (
                "Choose the folder “Formats” and MP3 as the new format.",
                "All seven can be converted. Before you start, the page says what happens to the "
                "old files and that some songs lose a little quality.",
            ),
            (
                "Convert them.",
                "Seven MP3 files with the same tags and cover.",
            ),
            (
                "Undo.",
                "The seven old files are back and the MP3 files are gone.",
            ),
            (
                "Convert again, but keep the old files.",
                "Afterwards both are there: the old songs and seven MP3 files.",
            ),
            (
                "Convert “Wave” to Opus and listen to both.",
                "The new song sounds as bright as the old one. The page says that Opus works at "
                "48 kHz and that this adds no detail.",
            ),
        ),
    ),
    Tool(
        "look-alikes",
        "Fingerprint look-alikes",
        AUDIO,
        ("look_alikes",),
        "“Copper Rain” and “Window Seat” lie in “Workshop / Copies” four times each: one FLAC, two "
        "good MP3 files and a poor one from an old player. Six more songs are there twice.",
        (
            (
                "Open the group “Copper Rain”.",
                "You see the four copies side by side: format, quality, length and folder. The "
                "FLAC is named as the best.",
            ),
            (
                "Listen to two of them.",
                "They sound the same.",
            ),
            (
                "Remove the poor copy “Copper Rain (old)”.",
                "The question names the file that goes and the one that stays.",
            ),
            (
                "Undo.",
                "The copy is back, and the group shows four again.",
            ),
            (
                "Open the group “Stapler”.",
                "The same song on two albums. The page shows both albums, so that you don't remove "
                "one by mistake.",
            ),
        ),
    ),
)

_STYLE: Final = """
:root{--page:#f6f7fb;--card:#fff;--ink:#1c2230;--soft:#5a6377;--line:#dfe3ec;--key:#4746c8;
--good:#1f7a4d;--bad:#a8321f;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--page:#12151d;--card:#1b202b;--ink:#e9ecf4;--soft:#a5aec2;
--line:#303747;--key:#a5a6ff;--good:#6fd6a3;--bad:#ff9d8a}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:16px/1.5 "Segoe UI",system-ui,sans-serif}
main,header{max-width:860px;margin:0 auto;padding:0 20px}
header{padding-top:32px}h1{font-size:28px;margin:0 0 8px}h2{font-size:20px;margin:36px 0 12px}
h3{font-size:17px;margin:0}p{margin:6px 0}.soft{color:var(--soft)}
.bar{position:sticky;top:0;z-index:1;background:var(--page);border-bottom:1px solid var(--line);
display:flex;flex-wrap:wrap;gap:12px;align-items:center;padding:12px 20px}
.bar div{max-width:820px;width:100%;margin:0 auto;display:flex;flex-wrap:wrap;gap:12px;
align-items:center}#count{margin-right:auto;font-weight:600}
button{font:inherit;color:var(--key);background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:7px 14px;cursor:pointer;min-height:40px}
button:focus-visible,input:focus-visible,textarea:focus-visible,summary:focus-visible{
outline:3px solid var(--key);outline-offset:2px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;
margin:0 0 14px}
ol{list-style:none;margin:12px 0;padding:0}ul{padding-left:20px}ul li{margin:6px 0}
ol li{border-top:1px solid var(--line);padding:12px 0}
li p{margin:0 0 4px}.do{font-weight:600}.then::before{content:"Then: ";color:var(--soft)}
fieldset{border:0;margin:6px 0 0;padding:0;display:flex;flex-wrap:wrap;gap:4px 20px}
legend{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
fieldset label{display:inline-flex;align-items:center;gap:8px;min-height:32px;cursor:pointer}
input{width:18px;height:18px;accent-color:var(--key);margin:0}
.fine:has(:checked){color:var(--good)}.wrong:has(:checked){color:var(--bad)}
textarea{width:100%;min-height:64px;font:inherit;color:inherit;background:var(--page);
border:1px solid var(--line);border-radius:8px;padding:8px 10px;resize:vertical}
.note{display:block;margin-top:4px}code{font-family:Consolas,monospace;font-size:15px}
footer{max-width:860px;margin:0 auto;padding:8px 20px 48px}
@media print{.bar{display:none}body{background:#fff}ol li{break-inside:avoid}}
"""

_SCRIPT: Final = """
const place = "beatneat-trial:";
const fields = [...document.querySelectorAll("[data-keep]")];
function kept(name) { try { return localStorage.getItem(place + name) } catch { return null } }
function keep(name, value) {
  try {
    if (value) localStorage.setItem(place + name, value);
    else localStorage.removeItem(place + name);
  } catch { document.getElementById("lost").hidden = false }
}
function count() {
  const names = new Set(fields.filter(f => f.type === "radio").map(f => f.name));
  const chosen = [...names].map(n => document.querySelector(`input[name="${n}"]:checked`));
  const done = chosen.filter(Boolean), wrong = done.filter(f => f.value === "wrong");
  document.getElementById("count").textContent =
    `${done.length} of ${names.size} tried` + (wrong.length ? `, ${wrong.length} not right` : "");
}
for (const field of fields) {
  const name = field.type === "radio" ? field.name : field.id;
  if (field.type === "radio") field.checked = kept(name) === field.value;
  else field.value = kept(name) || "";
  field.addEventListener("input", () => { keep(name, field.value); count() });
}
count();
function notes() {
  const lines = [];
  for (const tool of document.querySelectorAll("section[data-tool]")) {
    const wrong = [...tool.querySelectorAll("li")].filter(
      li => li.querySelector('input[value="wrong"]:checked'));
    const note = tool.querySelector("textarea").value.trim();
    if (!wrong.length && !note) continue;
    lines.push(tool.querySelector("h3").textContent);
    for (const li of wrong) lines.push("  Not right: " + li.querySelector(".do").textContent);
    if (note) lines.push("  " + note.replaceAll("\\n", "\\n  "));
  }
  return lines.join("\\n") || "No notes.";
}
document.getElementById("copy").addEventListener("click", async event => {
  const text = notes(), box = document.getElementById("all");
  box.value = text; box.hidden = false;
  try { await navigator.clipboard.writeText(text); event.target.textContent = "Copied" }
  catch { box.select(); event.target.textContent = "Press Ctrl+C to copy" }
  setTimeout(() => event.target.textContent = "Copy my notes", 3000);
});
document.getElementById("print").addEventListener("click", () => print());
document.getElementById("clear").addEventListener("click", () => {
  if (!confirm("Clear all ticks and notes on this page?")) return;
  for (const field of fields) {
    keep(field.type === "radio" ? field.name : field.id, "");
    if (field.type === "radio") field.checked = false; else field.value = "";
  }
  count();
});
"""

_INTRO: Final = """
<p>This is a second BeatNeat with made-up music, made-up artists and made-up servers. It can't reach
your own BeatNeat, your music, Plex or the internet, so try anything.</p>
<ul>
<li><b>Open it</b> with <code>Start trial.cmd</code>. The window's title says “Trial copy: made-up
music and a made-up Plex, not your own”. Search for its artists, for example Juniper Vale: yours
aren't in it. It takes about 20 seconds, because it first checks that it is on its own.</li>
<li><b>Start over</b> with <code>Reset trial.cmd</code> (close the window first). Everything you
changed is as before. Your notes here stay.</li>
<li><b>Undo</b> is in the tool after a change, and in Activity. Try it often.</li>
<li>Links to websites don't open in the trial, and it can only read and save files in its own
folder. Deleted files go to a folder of the trial, not to your Recycle Bin.</li>
<li>Names of buttons can differ a little from this page while the tools move to their new
pages.</li>
</ul>
"""


def _new() -> str:
    lines = "".join(f"<li><b>{escape(name)}.</b> {escape(text)}</li>" for name, text in NEW)
    return (
        f"<h2>New since the copy of {escape(SINCE)}</h2>"
        f'<section id="new"><ul>{lines}</ul></section>'
    )


def _step(tool: Tool, number: int, do: str, then: str) -> str:
    name = f"{tool.key}-{number}"
    return (
        f'<li><p class="do">{escape(do)}</p><p class="then">{escape(then)}</p>'
        f"<fieldset><legend>Did it work?</legend>"
        f'<label class="fine"><input type="radio" data-keep name="{name}" value="fine">Works'
        f'</label><label class="wrong"><input type="radio" data-keep name="{name}" value="wrong">'
        f"Not right</label></fieldset></li>"
    )


def _tool(tool: Tool) -> str:
    steps = "".join(_step(tool, n, do, then) for n, (do, then) in enumerate(tool.steps, 1))
    note = f"{tool.key}-note"
    return (
        f'<section data-tool="{tool.key}"><h3>{escape(tool.name)}</h3>'
        f'<p class="soft">{escape(tool.about)}</p><ol>{steps}</ol>'
        f'<label class="note" for="{note}">What is wrong, or what would you change?</label>'
        f'<textarea id="{note}" data-keep></textarea></section>'
    )


def page() -> str:
    parts = []
    for group in dict.fromkeys(tool.group for tool in TOOLS):
        parts.append(f"<h2>{escape(group)}</h2>")
        parts += [_tool(tool) for tool in TOOLS if tool.group == group]
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>BeatNeat trial: what to try</title><style>{_STYLE}</style></head><body>"
        f"<header><h1>BeatNeat trial: what to try</h1>{_INTRO}"
        '<p id="lost" hidden class="soft">This browser does not keep your notes. Print the page or '
        "copy them before you close it.</p></header>"
        '<div class="bar"><div><span id="count" role="status"></span>'
        '<button id="copy" type="button">Copy my notes</button>'
        '<button id="print" type="button">Print</button>'
        '<button id="clear" type="button">Clear all</button></div></div>'
        f"<main>{_new()}{''.join(parts)}</main>"
        '<footer><textarea id="all" hidden readonly aria-label="All notes"></textarea></footer>'
        f"<script>{_SCRIPT}</script></body></html>\n"
    )
