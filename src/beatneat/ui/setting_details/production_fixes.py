"""Explanations of settings on three Settings tabs: what a generated text cover shows
(Settings > Artwork), the research share of the shared provider rate limiters (Settings >
Providers), a tagger's identity that the file's own names contradict (Settings > Naming, beside
the accuracy engine) and the spelling approved credits are written in (Settings > Naming, beside
the artist-name source).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "representative_generated_cover_text": SettingDetails(
        decides=(
            "What the locally generated text cover shows when Find a Representative Image "
            "offers one (Write a cover > Find a Representative Image, and Full Auto under "
            "Representative covers in Full Auto set to Automatically when no original "
            "exists). The cover is drawn from text: the headline large, a rule, then the "
            "artist line. The texts the reviewer passes (`reviewer_values`) win over the "
            "file's tags: an ASCII spelling of the act the reviewer typed is drawn, not the "
            "file's accented one. Find a Representative Image takes `generated_text` to "
            "choose per call."
        ),
        options=(
            choice(
                "album_and_artist",
                "The album and the artist · Recommended",
                "The album (else the track's title) as the headline, the album artist (else the "
                "artist) and the year below.",
            ),
            choice(
                "artist_only",
                "The artist alone",
                "The act's name as the headline and nothing else: one cover an act's loose "
                "tracks can share (the file's title is never used, and no year: they are of "
                "different years). Without an artist the album is the headline.",
            ),
            choice(
                "album_only",
                "The album alone",
                "The album (else the title) and its year, without the artist line.",
            ),
        ),
        default=(
            "The album and the artist: a cover names the release it stands in for. The two "
            "other choices serve a cover that stands in for more than one track: a cover shared "
            "by an act's loose tracks cannot carry one track's title."
        ),
        example=(
            'A loose track "Values Song" by "Values Artist" without an album: the album and '
            'the artist draws "Values Song" over "Values Artist"; the artist alone draws '
            '"Values Artist", the same cover for every loose track of the act. Letters '
            "Pillow's bundled font lacks (é, ö, Cyrillic, Greek, CJK) are drawn with an "
            "installed font (Segoe UI, Arial, Microsoft YaHei on Windows; DejaVu or Noto on "
            "Linux), not as empty boxes."
        ),
        interactions=(
            "Representative covers: generated text cover decides whether a generated cover is "
            "offered at all; the kinds and their order (Representative covers: kinds) decide "
            "what is offered before it. A cover a reviewer pinned keeps the text it was drawn "
            "with: its address is its text."
        ),
        when_to_change=(
            "Choose the artist alone before pinning one cover for many loose tracks of one act; "
            "the album alone for a release whose artist line would only repeat the album title."
        ),
        safety=(
            "A generated cover is always marked representative and generated, never claimed as "
            "the release's front; every cover write's checks, backup, journal and Undo apply."
        ),
    ),
    "provider_rate_research_share": SettingDetails(
        decides=(
            "While research and other callers wait on one limiter, such as MusicBrainz's one a "
            "second, 50 % gives them alternate turns, and 80 % gives research four turns in five "
            "so a chunk slows less. The split applies to every provider limited by a process-wide "
            "rate. Batch research is Process To Approval, Deep Research and identification (Full "
            "Auto's research included); the others are artwork discovery (the batch cover search, "
            "Full Auto's and the tranche's cover searches), representative and cover-upgrade "
            "searches and every other operation. A single search a person waits for (the desktop's "
            "artwork search, one the cover search or Find a Representative Image call) always goes "
            "first. Activity reports each limiter's requests and waits by caller "
            "(`provider_limiters`)."
        ),
        options=(
            level(
                "50 %",
                "Research and the others take turns while both wait: neither waits for the "
                "other's whole queue.",
            ),
            level(
                "51-90 %",
                "Research gets that share of the turns while both wait (80: four requests in "
                "five), so a research chunk slows less while discovery runs.",
            ),
            level(
                "10-49 %",
                "The others get the larger share (20: discovery four requests in five), for "
                "cover work that should not wait behind a long research run.",
            ),
        ),
        default=(
            "50 %: when the waiting threads win the limiter in no particular order, a Deep "
            "Research chunk can take two or more times as long while artwork discovery runs, "
            "with limiter waits of many minutes per chunk; turns in equal share bound each "
            "side's wait."
        ),
        interactions=(
            "Each provider's own rate (MusicBrainz requests per second, Requests per second "
            "...) still decides how many requests a second there are; this setting only "
            "decides whose turn the next one is. When only one kind waits it gets every turn. "
            "Research beside writes is about media writes, not provider requests."
        ),
        when_to_change=(
            "Raise it while a large research run matters most and discovery can wait; lower it "
            "while reviewers are choosing covers during a research run."
        ),
        safety=(
            "No provider is asked faster than its rate whatever the value; the circuit breakers, "
            "the cache and the request coalescing are unchanged."
        ),
        example=(
            "At 50 percent, when a batch and an interactive lookup both need the same provider, "
            "each can use about half its request capacity."
        ),
    ),
    "research_embedded_identity_conflict": SettingDetails(
        decides=(
            "Whether Deep Research trusts a file's tags when an automatic tagger wrote them (the "
            "file carries AcoustID or MusicBrainz ids: Windows Media Center's or Picard's "
            "lookup) while the file name and folders name another song and another act or "
            "album. Research searches the tags it finds, so without this check it repeats such "
            "tags as high-confidence proposals."
        ),
        options=(
            choice(
                "review",
                "Hold them for Review · Recommended",
                "A proposal that only repeats those tags gets a recording confidence of at most "
                '0.70, the marker "embedded tagger identity conflicts with the file and folder '
                'names" and evidence naming the conflict; Full Auto holds it on every route, '
                "and research never settles the track as already correct. A file name of no "
                'evidence ("Track 03", only digits) and generic folders (Music, CD1, a letter '
                "range, and your Library container folders and intake folders) never count as a "
                "conflict.",
            ),
            choice(
                "off",
                "Trust the tags",
                "Such proposals keep the confidence research gave them.",
            ),
        ),
        default=(
            "Hold them for Review: an automatic tagger's lookup can name an entirely different "
            "recording (a song tagged as a language lesson, folk tracks tagged as unrelated "
            "acts), and research would repeat that identity at high confidence."
        ),
        example=(
            'A Sediment House song, "01 Heel.mp3" in the folder "Sediment House - Life, Love and '
            'the Pur$uit of Poverty", carries an AcoustID id and a MusicBrainz release id whose '
            'tags name the Pimsleur lesson "French 2A Reading Lesson 16": the Pimsleur proposal '
            "drops from 0.95 to 0.70 and waits for Review, while a Sediment House proposal "
            'research also found keeps its own confidence. Folk tracks of "A\' The Best" tagged '
            'Casual and Aimee Mann, and "Sesame Street-Big Bird-Kermit Stoned" tagged The House '
            "of Commons, are held the same way."
        ),
        interactions=(
            "Fingerprint against the file name is the opposite case: the file's own "
            "fingerprint agrees with the tags; a tagger's ids are not a fingerprint of this "
            "file's audio. Research already finished is not redone by a change: research the "
            "track again (Deep Research)."
        ),
        when_to_change=(
            "Turn it off for a library whose file names are arbitrary while its tags were set "
            "by a trusted tagger."
        ),
        safety=("Research writes no file whatever the value; Review and Apply decide every write."),
    ),
    "fill_missing_song_artists": SettingDetails(
        decides=(
            "The list lets a server find a song under each artist. The Artist tag still "
            "shows the usual credit. The album artist stays the same."
        ),
        options=(
            on(
                "Save each name as credited on the approved MusicBrainz recording when "
                "the Artist tag and artist IDs cover the whole credit in order."
            ),
            off("Use the usual tag handling without adding a list."),
        ),
        default="Off. Some servers only read the Artist tag.",
        interactions=(
            "Only collaborations get a list. Full Auto adds one when it already has other "
            "tags to write. For a finished song, Fill needs the matching IDs in the file "
            "and an empty list. It never changes IDs. With this option on, MP3 and MP2 "
            "files with ID3v2.4 keep that version on every edit, even for solo songs. "
            "Files that have the list keep the newer version with the option off too. "
            "With ID3v2.3, Apply can remove an outdated list but cannot add a new one, "
            "unless you turn on Change older MP3 tags for the list. "
            "Preview again if you change the option."
        ),
        when_to_change=(
            "Navidrome, Kodi, Music Assistant and Emby read this list. Jellyfin reads it "
            "when its library option Prefer non-standard artists tag is on. Plex ignores "
            "it. Emby reads only the first name in M4A files."
        ),
        safety=(
            "When artists change, Apply and Full Auto can replace or remove a list that "
            "exactly matches the names and IDs you applied earlier to that song. BeatNeat "
            "keeps the original for Undo even with Database history only. Personal lists "
            "stay in place without holding up Full Auto. A new list follows your backup "
            "setting. Choose full backups for Undo."
        ),
        example=(
            "With Primary artist only (the default), the guest stays in the title and "
            "there is no list. Choose Include and standardize featured artist to keep "
            "The Alders feat. The Feathers in Artist and save both names separately."
        ),
    ),
    "song_artists_id3v24": SettingDetails(
        decides=(
            "What happens when a song should get a list of separate artists, but its MP3 or "
            "MP2 tag is ID3v2.3. Some servers combine the names of such a list into one artist."
        ),
        options=(
            on("Change the tag to ID3v2.4 in the same write that adds the list."),
            off("Keep the tag's version and leave the list out."),
        ),
        default=(
            "Off. Some old car stereos and older Windows versions show ID3v2.4 files without "
            "title or artist."
        ),
        interactions=(
            "It needs Save each song artist separately. A song that gets no list keeps its "
            "version. So does a tag that holds data without an exact place in ID3v2.4, such as "
            "a damaged field. Every other field is carried over with the same value. The "
            "preview has its own Tag version line and counts these files. Files that have "
            "the list keep the newer version on every later edit, whatever you choose here, so "
            "an album can hold both versions. "
            "Turning the options off only stops new lists and version changes. Preview again "
            "if you change the option."
        ),
        when_to_change=(
            "Turn it on when your server reads the list and every player you use reads "
            "ID3v2.4. Try one song in your car or on an older computer first."
        ),
        safety=(
            "Apply and Full Auto keep the original of each changed file, even with Database "
            "history only. Fill needs full backups and otherwise leaves the list out. Undo "
            "brings back the exact original file."
        ),
        example=(
            "The Alders feat. The Feathers is an MP3 with ID3v2.3. The preview shows both "
            "names under Separate artists and ID3v2.3 → ID3v2.4 under Tag version."
        ),
    ),
    "artist_names_alphabet": SettingDetails(
        decides=(
            "Whether an artist or album artist written in an alphabet you don't read is "
            "written in yours. The name is the artist's main alias at MusicBrainz for your "
            "language. BeatNeat never makes up a spelling."
        ),
        options=(
            on(
                "Write the MusicBrainz name in your alphabet. Library > Artist names converts "
                "each artist with one preview, and new approvals use it too."
            ),
            off("Keep every name in its own alphabet."),
        ),
        default="Off. Names stay as MusicBrainz and your files spell them.",
        interactions=(
            "Your own choice of an artist's spelling and the band's preferred spellings come "
            "first. Then the name in your alphabet, then Plex's spelling. An approval converts "
            "only its own MusicBrainz artist, and a name another artist in your library uses "
            "stays. Full Auto converts a name only in a song it writes anyway, the album "
            "artist with the artist. Song titles, albums, sort names and other credits never "
            "change. Without a MusicBrainz name for your language, the original stays and "
            "Artist names links to the artist's page."
        ),
        when_to_change=(
            "Turn it on when you can't read some artists' names. Then look up names in your "
            "alphabet in Library > Artist names and preview the changes."
        ),
        safety=(
            "Every change is previewed and confirmed. Undo restores the original names, and "
            "the files' MusicBrainz artist IDs always lead back to them. Turning it off makes "
            "Artist names offer the original names again, only for the songs BeatNeat changed."
        ),
        example="Тихий Лис is written Tikhiy Lis, and ひかり森 is written Hikari Mori.",
    ),
    "artist_names_alphabet_languages": SettingDetails(
        decides=(
            "Which language's MusicBrainz names you want, in order. BeatNeat takes the "
            "first language that has a main alias for the artist."
        ),
        options=(
            level("en (default)", "English names: mostly the Latin alphabet."),
            level(
                "Language codes",
                "MusicBrainz codes such as de, fr, es, ja or en_GB, separated by commas. "
                "An exact code such as en_GB comes before plain en.",
            ),
        ),
        default="en: the English names, which MusicBrainz has for most artists.",
        interactions=(
            "Read only while Artist names in your alphabet is on. A change takes effect at "
            "once for saved MusicBrainz answers."
        ),
        when_to_change="Choose your own language, or add a second one as a fallback.",
        safety="Nothing changes until you preview and confirm in Library > Artist names.",
        example="de, en: a German name first, otherwise the English one.",
    ),
    "artist_names_alphabet_scripts": SettingDetails(
        decides=(
            "Which alphabets you read. A name written only in these never changes. Digits "
            "and punctuation belong to no alphabet."
        ),
        options=(
            level("Latin (default)", "Names in other alphabets are written in yours."),
            level(
                "Several",
                "Names separated by commas: Latin, Cyrillic, Greek, Arabic, Hebrew, Chinese "
                "characters, Japanese kana, Korean, Thai, Devanagari, Armenian, Georgian.",
            ),
        ),
        default="Latin: names in any other alphabet are written in Latin letters.",
        interactions="Read only while Artist names in your alphabet is on.",
        when_to_change="Add each alphabet you read, so names in it keep their own spelling.",
        safety="Nothing changes until you preview and confirm in Library > Artist names.",
        example=(
            "Latin, Cyrillic: Тихий Лис stays Тихий Лис, and ひかり森 is written Hikari Mori."
        ),
    ),
    "fill_missing_sort_names": SettingDetails(
        decides=(
            "With it, a player lists The Alders under A. The artist and album artist each have a "
            "separate sort name. The name shown on screen stays the same."
        ),
        options=(
            on(
                "Fill an empty sort name when the approved MusicBrainz release has one "
                "artist for that credit, with a matching ID and main name."
            ),
            off("Leave sort names as they are."),
        ),
        default="Off. Some people choose their own filing order.",
        interactions=(
            "Full Auto only adds sort names when it already has other tags to write. "
            "A joint credit, another name for the same artist or missing research leaves that "
            "field empty. Start Identify or Deep Research for the song to update older results. "
            "Automatic processing uses the saved page. "
            "MP3, MP2, M4A, MP4, FLAC, Ogg Vorbis and "
            "Opus can hold both names. Other formats are not supported."
        ),
        when_to_change="Turn it on if your player uses sort names to alphabetize your Library.",
        safety=(
            "A change of artist can remove that artist's old sort name, including one you "
            "entered. A spelling change keeps it. The preview shows the replacement or an "
            "empty field. Fill only adds missing names. "
            "Undo requires a retained backup. Database history alone cannot restore the file."
        ),
        example="The band still appears as The Alders. Its sort name is Alders, The.",
    ),
    "approved_credit_spelling": SettingDetails(
        decides=(
            "The exact spelling an approval writes for the artist and album artist (Review "
            "approvals, Full Auto, the tranche jobs, and the Apply manifest of the desktop and "
            "every interface). Plex files albums and artists by the exact album-artist string, "
            "so a write that spells an act differently from the rest of the Library makes it a "
            "second Plex artist."
        ),
        options=(
            choice(
                "library",
                "The Library's spelling · Recommended",
                "The artist-name authority's recorded spelling (Library > Artist Names); else "
                "the spelling the Library already uses most for that act, album-artist tags "
                'first (the same act: case, "The", "&"/"and", typographic marks, spacing); else '
                'the act without a quoted nickname (Missy "Misdemeanor" Elliott -> Missy '
                "Elliott); else the one Library act that differs only by the diacritics a "
                "provider dropped (Zhane -> Zhané; never the reverse); else a MusicBrainz alias "
                "of the artist the Library knows. A featured credit converges its primary act; "
                "several acts in one tag stay as they are.",
            ),
            choice(
                "as_researched",
                "As researched",
                "The candidate's spelling, unless the artist-name authority recorded one.",
            ),
        ),
        default=(
            "The Library's spelling: research candidates often spell an act otherwise than the "
            'Library and Plex already do (Missy "Misdemeanor" Elliott, Zhane, Tony Toni Tone, '
            'T\'Pau with a straight apostrophe, "Miracles", Bruce Hornsby and the Range and '
            "Louis Jordan and His Tympany Five, where the Library has Missy Elliott, Zhané, "
            "Tony! Toni! Toné!, T'Pau with a typographic apostrophe, The Miracles, Bruce "
            "Hornsby & The Range and Louis Jordan & His Tympany Five), and each such write "
            "would make a second Plex artist."
        ),
        interactions=(
            "Artist name spelling decides the spellings Library > Artist Names records; a "
            "recorded spelling wins here too. A Review lock on the artist keeps the file's "
            "own spelling. The Library's spellings are read once and kept five minutes."
        ),
        when_to_change=(
            "Choose As researched while you are deliberately moving an act to MusicBrainz's "
            "spelling across the Library (Library > Artist Names is the tool for that)."
        ),
        safety=(
            "Only the spelling of the same act changes; another act is never chosen (a nickname, "
            "a diacritic or an alias counts only when exactly one Library act matches). The "
            "write's preview, backup, verification and Undo are unchanged."
        ),
        example=(
            "Your Library already uses Alder Lane and the candidate says ALDER LANE. The "
            "Library's spelling keeps the approved credit consistent."
        ),
    ),
}
