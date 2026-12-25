"""Explanations of Settings > Tags and names > Genres (0.8.21): junk
genres, one spelling per genre, single or multiple genres, descriptors, content labels, the
merges, and the genre repair's sources, scope and mirror folders.
"""

from __future__ import annotations

from beatneat.providers.lastfm_top_tags import LASTFM_API_TERMS_URL, LASTFM_PERSONAL_USE
from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_REPAIR = "Tools > Genres (Planning the genre repair / preview / confirmation)"

DETAILS: dict[str, SettingDetails] = {
    "junk_genres": SettingDetails(
        decides=(
            "Which genre values are junk, never a real genre. A junk genre counts as no genre "
            "everywhere: Review shows no genre, no proposal, approval or tool write carries it "
            "(duplicates, written twins, reviewers' values, artist names, credits, release IDs, "
            "deep research, Full Auto, tranches), and " + _REPAIR + " restores the real genre. "
            "Names match without regard to case or spacing; a joined value that names one "
            '("Alternative Rock/BadMusic") is junk too and keeps its real parts.'
        ),
        options=(
            level(
                "One name per line",
                "Up to 50 names of at most 100 characters each, without '/' or ';'. The entry "
                '"(garbled text)" stands for any value with mojibake characters (a name saved '
                "in one code page and read in another); remove it to keep such values.",
            ),
            level("Empty", "No genre is junk; nothing is removed."),
        ),
        default=(
            "BadMusic, Other, genre, General Unclassifiable, default, Miscellaneous, misc, "
            "Unknown, None, Various, rp and (garbled text). "
            '"BadMusic" is a value another program can write into many files at once; the '
            "others are placeholders taggers leave."
        ),
        interactions=(
            "Genre repair: sources decides where a junk genre's replacement comes from; Genre "
            "repair: files decides whether missing genres are repaired too."
        ),
        when_to_change=(
            "Add a placeholder your files carry that is not a genre, or remove a name you use as "
            "a real genre."
        ),
        safety=(
            "Changing the list writes nothing. A junk genre is removed only by a write you "
            "confirm, with its verified backup, the journal and Undo."
        ),
        example=(
            'A Review proposal for a file tagged "BadMusic" whose candidate has no genre shows '
            'no genre and writes none; before, it carried "BadMusic" forward.'
        ),
    ),
    "genre_spelling": SettingDetails(
        decides=(
            "By default a genre's case and spacing variants take the spelling most files use, so "
            "18,822 files saying Rock, 45 rock and 23 ROCK all become Rock; a tie goes to "
            "capitals at word starts. Write paths write that spelling, the genre repair plans "
            "files with another one (reason Minority spelling) and Analytics labels each genre "
            "with it."
        ),
        options=(
            choice(
                "most_common",
                "The most common spelling · Recommended",
                "Every genre is written and labelled in the spelling most of the library's "
                "files use; a tie goes to the spelling with capitals at word starts.",
            ),
            choice(
                "leave",
                "Leave every spelling as it is",
                "Spellings are written and shown as the files have them.",
            ),
        ),
        default="The most common spelling: one spelling per genre.",
        interactions="Genre merges map different names of one genre to one name first.",
        when_to_change="Choose Leave to keep a deliberate spelling a minority of files use.",
        safety=(
            "Changing it writes nothing; each repair write is previewed, backed up and undoable."
        ),
        example='18,822 files say "Rock", 45 "rock" and 23 "ROCK": all become "Rock".',
    ),
    "genre_values": SettingDetails(
        decides=(
            "By default a tag such as Blues Rock/Hard Rock is written as two separate genres, "
            "never one A/B text, and under One genre only the one MusicBrainz supports most for "
            'the recording. The choice also decides what happens to a list value ("Pop Rock; '
            'Rock Music"), a descriptor with its style and a Holiday track whose holiday is '
            "clear."
        ),
        options=(
            choice(
                "multiple",
                "Several genres when they fit · Recommended",
                "A track may carry several genres, written in the form Several genres in a file "
                'names (never one "A/B" text). The genre repair writes a list, a descriptor with '
                "its style and a Holiday track with its holiday as several genres. A junk or "
                "missing genre is restored with its most applicable genre, and the other genres "
                "its evidence names are offered in the pre-review (More genres possible).",
            ),
            choice(
                "single",
                "One genre: the most applicable",
                "One genre per track: the one the research evidence supports most (MusicBrainz's "
                "genres for the recording and release, the deep-research candidates), then the "
                "artist's other files, then the library; never simply the first one listed.",
            ),
        ),
        default=(
            "Several genres when they fit: a track that belongs to two styles keeps both instead "
            "of losing one."
        ),
        interactions=(
            "Genre descriptors decides whether a descriptor keeps its place beside the style."
        ),
        when_to_change="Choose One genre for players that show only the first genre.",
        safety="Changing it writes nothing; the plan shows every row before a confirmed write.",
        example=(
            '"Blues Rock/Hard Rock": with Several, both are written as two genres; with One, the '
            "one MusicBrainz supports for the recording is written."
        ),
    ),
    "genre_multi_value_format": SettingDetails(
        decides=(
            "How a file stores several genres when a write gives it more than one. The formats "
            "differ, and Plex reads only some of their forms: it splits a genre text at "
            'semicolons, never at "/", and reads ID3v2.4\'s separate values (Plex Media Server '
            "1.40 and later). Set the music library's Genres option in Plex to Embedded Tags so "
            "Plex uses the files' genres."
        ),
        options=(
            choice(
                "plex",
                "As Plex reads them · Recommended",
                "Separate values in ID3v2.4, FLAC, Ogg and APE tags; one value joined with "
                'semicolons ("Rock;Pop", no spaces) in ID3v2.3, MP4 and WMA tags, which Plex '
                "splits. BeatNeat saves ID3v2.3 unless a file needs ID3v2.4.",
            ),
            choice(
                "separate",
                "Each format's own list",
                "Separate values wherever the format has them (several MP4 values and WMA "
                'attributes too) and "/" in ID3v2.3, which has no list of its own. Plex shows '
                'an ID3v2.3 "Rock/Pop" as one genre, and older Plex versions read only one MP4 '
                "or WMA value.",
            ),
            choice(
                "semicolon",
                "One value joined with semicolons",
                'One value such as "Rock;Pop" in every format, for players that read only one '
                "value. Players that do not split at semicolons show it as one genre.",
            ),
        ),
        default=(
            "As Plex reads them: every genre shows up in Plex, and other players read the same "
            "tags."
        ),
        interactions=(
            "Genres per track decides whether a track gets several genres at all. A file's "
            "genres are read in every form whatever this setting says. A joined value never "
            'starts with a genre that starts with a digit ("Rock;80s", not "80s;Rock"): Plex '
            "would read that text as a numeric genre code."
        ),
        when_to_change=(
            "Choose Each format's own list when another player that reads separate values "
            "matters more than Plex, or One value for a player that reads only the first value."
        ),
        safety=(
            "Changing it writes nothing; it applies to later writes, each previewed, backed up "
            "and undoable."
        ),
        example=(
            'Soft Rock and Folk Rock: an MP3 gets "Soft Rock;Folk Rock", a FLAC two GENRE '
            "fields; both show as two genres in Plex."
        ),
    ),
    "genre_hierarchy": SettingDetails(
        decides=(
            "With More specific genres first, Tools > Genres can check the order of several "
            "genres. It lists where a narrower genre such as Shoegaze could precede a broader "
            "one like Rock, without changing any file."
        ),
        options=(
            choice("off", "Keep the current order · Recommended", "Keep the order in each tag."),
            choice(
                "prefer_specific",
                "More specific genres first",
                "Show when a genre could come before a broader genre already on the same track.",
            ),
        ),
        default="Keep the current order of the genres stored in each track's tags.",
        interactions=(
            "After enabling it, open Tools > Genres and choose The order of several genres "
            "under Fix."
        ),
        when_to_change="Choose More specific genres first to inspect alternative orders.",
        example=(
            "A track tagged Rock and Shoegaze can list Shoegaze first while keeping both genres."
        ),
        safety="The audit lists suggested orders without changing the files.",
    ),
    "genre_discogs_styles": SettingDetails(
        decides=(
            "When on and Discogs is configured, Review shows an optional action for a selected "
            "track with release proof, linking each style it finds to its Discogs release; a "
            "genre change still needs Preview and Apply."
        ),
        options=(
            on("Show an optional Discogs styles action when the selected track has release proof."),
            off("Hide the Discogs styles action in Review."),
        ),
        default="On, so the offer is available on a verified release when Discogs is configured.",
        interactions=(
            "Uses the existing Discogs settings and Network privacy. The offer links each style "
            "to its Discogs release."
        ),
        when_to_change="Turn it off if you prefer to review a track without Discogs style offers.",
        safety=(
            "Only the explicit Review action fetches styles, unless Offer matching Discogs "
            "styles as genre proposals is on. A change still needs a separate Preview and "
            "confirmed Apply."
        ),
        example=(
            "A track has a verified Discogs release. With this on, Review offers to look up its "
            "styles when you select the track."
        ),
    ),
    "genre_lastfm_tags": SettingDetails(
        decides=(
            "Last.fm genre evidence stays off until Last.fm gives written approval. "
            f"{LASTFM_PERSONAL_USE} Read the Last.fm API terms at {LASTFM_API_TERMS_URL}"
        ),
        options=(
            on("Keep an earlier choice on file while lookups are unavailable."),
            off("Keep Last.fm genre evidence off."),
        ),
        default=(
            "Off. Last.fm genre evidence stays off until Last.fm approves the attribution badge "
            "and where it appears."
        ),
        interactions=(
            "The key is shared with the Last.fm source under Covers and art. "
            "Turning on Last.fm covers does not enable genre evidence."
        ),
        when_to_change=(
            "There is nothing to change while the option is unavailable. "
            "BeatNeat keeps your previous choice when you save Settings."
        ),
        safety=(
            "The genre setting sends no requests while it is unavailable. File paths and "
            "audio stay on this computer."
        ),
        example=(
            "If you switched this on in an earlier version, Review still offers no Last.fm "
            "genre lookup while approval is pending."
        ),
    ),
    "genre_discogs_style_proposals": SettingDetails(
        decides=(
            "When on, each research of a track whose exact Discogs release was proved asks "
            "Discogs once more, so a Synth-pop style joins a Pop proposal as the genre synth-pop, "
            "written only after approval and Apply."
        ),
        options=(
            on(
                "Research reads the verified release's styles and adds each matching style to the "
                "proposal as a genre, under its MusicBrainz name, with evidence that links the "
                "Discogs release."
            ),
            off(
                "Discogs styles reach a track only when you choose Discogs styles… in Review "
                "and add one."
            ),
        ),
        default="Off, so Discogs styles become genres only by your explicit choice in Review.",
        interactions=(
            "Needs Discogs catalog with a token, Discogs release proof and Exact source "
            "edition, because only a track whose exact Discogs release research proved gets "
            "styles. The genre tree and the genre rules decide which styles match, as for the "
            "Discogs styles offer. Under Genres per track: one genre, a style is added only to "
            "a proposal without a genre. Field write policies still apply when you Apply."
        ),
        when_to_change=(
            "Turn it on when you want Discogs styles in Review without opening Discogs styles… "
            "for each track."
        ),
        safety=(
            "Research only proposes: the genre is written when you approve and Apply the "
            "proposal. Each matching style is one more genre after the proposal's genres (or "
            "the file's, when the proposal has none); no genre is dropped. Each research "
            "of a proven track asks Discogs once more."
        ),
        example=(
            'A track tagged Pop has a verified Discogs release with the style "Synth-pop". With '
            "this on, its proposal shows the genres Pop and synth-pop, and the evidence links the "
            "Discogs release."
        ),
    ),
    "genre_descriptors": SettingDetails(
        decides=(
            "What happens to a descriptor genre (Genre descriptors: Live Performance, Ballad, "
            "Vocal, International, Oldies): it describes the recording, not its style."
        ),
        options=(
            choice(
                "add_style",
                "Keep the descriptor and add the style · Recommended",
                "The descriptor stays and the real style (from MusicBrainz, the earliest backup "
                "or a mirror copy) is added beside it, so live recordings stay easy to filter. "
                "The track then carries two genres, written as Several genres in a file says.",
            ),
            choice(
                "replace",
                "Replace the descriptor with the style",
                "The style replaces the descriptor when one is found; otherwise it stays. Also "
                "what One genre does.",
            ),
        ),
        default=(
            "Keep the descriptor and add the style: live recordings stay easy to filter and "
            "still name their style."
        ),
        interactions="Genre values One genre always replaces the descriptor when a style is found.",
        when_to_change="Choose Replace when the descriptor matters less to you than the style.",
        safety=(
            "Changing it writes nothing; a descriptor changes only through a confirmed repair "
            "write with its backup and Undo."
        ),
        example='A bootleg tagged "Live Performance" gets "Live Performance" and "Rock".',
    ),
    "genre_descriptor_values": SettingDetails(
        decides=(
            "The genre repair reads listed names such as Live Performance or Ballad as how a "
            "recording was made or what kind of track it is, not its style, ignoring case and "
            "spacing. Genre descriptors decides whether the real style is added beside them or "
            "replaces them. Decades (1950s to 2020s, in any spelling: 80s, '80s, 80's, 1980's, "
            "80S) are always descriptors too: they keep their digits and take the decade's most "
            "common spelling in the library."
        ),
        options=(
            level("One name per line", "Up to 50 names; case and spacing are ignored."),
            level("Empty", "No value in the list is a descriptor; decades still are."),
        ),
        default="Live Performance, Ballad, Vocal, International and Oldies.",
        interactions="Genre descriptors decides what happens to them.",
        when_to_change='Add a descriptor your library uses, such as "Instrumental".',
        safety=(
            "Changing the list writes nothing; a descriptor changes only through a confirmed "
            "repair write with its backup and Undo."
        ),
        example=(
            "Add Acoustic Session to the list so the genre repair treats it as a description of "
            "the recording and can look for a music style."
        ),
    ),
    "genre_content_labels": SettingDetails(
        decides=(
            "Which genre values are content labels: they describe what the files are (sound "
            "effects, test tones, radio promos) and are never merged, respelled or replaced."
        ),
        options=(
            level("One name per line", "Up to 50 names; case and spacing are ignored."),
            level("Empty", "No value is protected as a content label."),
        ),
        default=(
            "Sound Effects, Audio Test, Radio Promos, Science Fiction, Religious/Nature and Anime."
        ),
        interactions="Non-music content groupings write some of these labels.",
        when_to_change=(
            "Add a label your non-music files carry, such as a podcast or audiobook genre."
        ),
        safety=(
            "Changing the list writes nothing; a content label is never changed by the genre "
            "repair or a write path."
        ),
        example=(
            "Add Test Tone to keep that genre label exactly as written when you preview a genre "
            "repair."
        ),
    ),
    "genre_merges": SettingDetails(
        decides=(
            'Which genre names are merged into one: "Rock/Pop" and "Pop/Rock" into "Pop '
            'Rock", "Hip Hop" into "Hip-Hop/Rap", "General Rock" and "Rock Music" into '
            '"Rock". Write paths write the merged name and the genre repair plans files with '
            "the others (reason Merged name)."
        ),
        options=(
            level(
                "From=To, one per line",
                "Matched without regard to case or spacing; a name may be merged in a chain "
                '("General Rap" -> "Rap" -> "Hip-Hop/Rap"). A name with \'/\' named here is '
                "one genre, never a list.",
            ),
            level(
                "Patterns",
                '"General *=*" strips a leading "General " and "* Music=*" a trailing '
                '" Music". A line mapping a name to itself ("World Music=World Music") is '
                "an exception to the patterns.",
            ),
            level("Empty", "No genre is merged."),
        ),
        default=(
            "The General and Music patterns (except Contemporary "
            "Christian Music, Music Of Sweden, Music Of Latin America and World Music) and the "
            "synonyms for Pop Rock, R&B, Hip-Hop/Rap, Soundtrack, Electronic, Dance, Rock & "
            "Roll, Hard Rock, Punk, Alternative, Alternative Rock, Comedy and Singer/Songwriter. "
            "Holiday stays Holiday."
        ),
        interactions="Genre spelling then gives the merged name its most common spelling.",
        when_to_change="Add a synonym, or remove a merge you disagree with.",
        safety="Changing the map writes nothing; merges are written only by a confirmed repair.",
        example='"Rap & Hip Hop" (189 files) becomes "Hip-Hop/Rap".',
    ),
    "genre_restore_sources": SettingDetails(
        decides=(
            "By default Tools > Genres tries MusicBrainz's genre of the identified recording, "
            "release or release group, then the tags recorded from the file's first verified "
            "backup, then a mirror copy (Genre repair: mirror folders). MusicBrainz's genre comes "
            "from the stored research candidates, the cached recording details and the "
            "MusicBrainz mirror, and the backup's tags are those the journal recorded at the "
            "file's first write, or the backup file itself. The first source with a value wins."
        ),
        options=(
            level(
                "MusicBrainz, then the earliest backup, then a mirror copy · Recommended",
                "Your order (musicbrainz, backups, mirrors).",
            ),
            level(
                "Another order or fewer sources",
                "Any order of the three, each once; changing Settings takes the list.",
            ),
        ),
        default="MusicBrainz first, then the earliest backup, then a mirror copy.",
        interactions="Genre repair: mirror folders names the mirror copies.",
        when_to_change="Put mirror copies first to keep the genres your files had before.",
        safety=(
            "The sources are only read. A plan writes nothing; each repair write is previewed, "
            "backed up and undoable."
        ),
        example=(
            "If the matched MusicBrainz release has no genre and the earliest backup has Jazz, "
            "the default order proposes Jazz."
        ),
    ),
    "genre_repair_scope": SettingDetails(
        decides=(
            "By default the plan covers both a track tagged with a junk genre such as Unknown and "
            "one with an empty genre field; Junk genres only leaves the empty field as it is."
        ),
        options=(
            choice(
                "junk_and_missing",
                "Junk and missing genres · Recommended",
                "Files with a junk genre and files with none are planned.",
            ),
            choice("junk_only", "Junk genres only", "Files without a genre are left alone."),
        ),
        default=(
            "Junk and missing genres: real genres are restored, and a file with no genre "
            "is as incomplete as one with a junk genre."
        ),
        interactions="Spellings, merges, lists, descriptors and Holiday are planned either way.",
        when_to_change="Choose Junk only to leave untagged files for later.",
        safety=(
            "Changing it writes nothing; each repair write is previewed, backed up and undoable."
        ),
        example=(
            "With Junk genres only, a track tagged Unknown can get a repair proposal. An empty "
            "genre field stays as it is."
        ),
    ),
    "genre_restore_mirror_roots": SettingDetails(
        decides=(
            "Which folders hold a mirror copy of each Library root (a backup drive or a share "
            "with the same folder layout). The genre repair reads the copy at the file's earliest "
            "known path relative to its root; it never writes there."
        ),
        options=(
            level(
                "<library root>=<mirror folder>, one per line",
                "Up to 8 lines, both absolute (a drive or a share), read in order; for example "
                '"M:\\Music=D:\\Backup\\Music".',
            ),
            level("Empty", "No mirror copy is read."),
        ),
        default="Empty: mirror folders are this computer's paths.",
        interactions="Genre repair: sources decides where mirror copies come in the order.",
        when_to_change=(
            "Add each backup copy of your music (a second drive, a NAS share) so files with a junk "
            "genre get the genre their copy kept."
        ),
        safety=(
            "Mirror copies are opened read-only and are never written, moved or removed; the "
            "repair writes only the Library's own file, with a verified backup and Undo."
        ),
        example=(
            "For a library on M:/Music and a mirror on D:/Mirror, Genre repair reads the same "
            "relative album path under D:/Mirror."
        ),
    ),
    # 0.8.37 part QX: genres an older write lost.
    "genre_loss_restore": SettingDetails(
        decides=(
            "By default the plan proposes Rock and Blues again for a FLAC an older write left with "
            "Rock alone, from the journal's before-state, as long as Rock, its earliest backup's "
            "first genre, is still there. Older versions of BeatNeat kept only a file's first "
            "genre when they wrote a FLAC, Ogg, MP4, WMA or APE file. The genre-loss audit (the "
            "lost genres check) compares the genres the write's journal (or the backup file it "
            "names) recorded with the file's genres now; the plan lists each file with the reason "
            "Genres an older write lost."
        ),
        options=(
            choice(
                "collapsed",
                "When the write kept the first genre · Recommended",
                "Proposed when the file still has the earliest backup's first genre (the old "
                "writers' trace). A file whose first genre changed since is listed only.",
            ),
            choice(
                "all",
                "Also when the first genre changed since",
                "Every file with lost genres is proposed, also when a later write or the genre "
                "repair changed its first genre.",
            ),
            choice("off", "Off", "The plan leaves these files out; the audit still lists them."),
        ),
        default=(
            "When the write kept the first genre: those genres were lost by accident. A changed "
            "first genre may have been changed on purpose."
        ),
        example=(
            "A FLAC tagged Rock and Blues was written for its title in October; it came out with "
            "Rock alone. The plan proposes Rock and Blues again, from the journal's before-state."
        ),
        interactions=(
            "Needs Genres per track = Several genres (Genres per track); under One genre "
            "nothing is proposed. Junk genres, merges and spellings apply to the restored "
            "genres."
        ),
        when_to_change="Choose Also when the first genre changed since to review those too.",
        safety=(
            "Changing it writes nothing; each repair is previewed, written with a verified backup "
            "and undoable from Activity."
        ),
    ),
}

__all__ = ["DETAILS"]
