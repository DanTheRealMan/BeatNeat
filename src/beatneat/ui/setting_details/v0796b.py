"""Explanations of the non-music content rules and Plex regrouping.

The content rules decide how comedy clips, sound bites, commercials, station carts, TV themes,
test tones, sound-effects releases and personal recordings are recognised and grouped; each is
a selectable setting with a real example. With them come the content-class feature's settings
(clearing fields in values rows, short clips' fingerprints, representative-cover keywords and
same-name acts, local speech recognition) and Plex regrouping after tag writes (tracks Plex
keeps in one-track album containers or under an unrelated artist). The content-rule rows are
Settings > Naming rows below the rule conflicts (``ui/v0796b_settings.py``); the fingerprint
rows are Settings > Fingerprinting rows, the cover rows Settings > Artwork rows, the Plex rows
Settings > Integrations rows.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_AUDIT = (
    "content classes check (read-only) classifies files and content classes groupings "
    "(read-only) turns them into the values rows these rules give; the rows are written only "
    "after a reviewer's decision or a tranche, through the preview, a verified backup and "
    "Undo. Every interface reads the same saved setting."
)
_SAFE = (
    "The rule only shapes proposed values: nothing is written without a reviewer's decision or "
    "a tranche row, the usual preview, a verified backup and Undo. A real release's track always "
    "keeps its release, and a reviewer's own values are written as they stand."
)
_PLEX_SAFE = (
    "Only Plex's own grouping changes: no media file is touched. A merge is journaled (the "
    "Plex regrouping journal) with each container's rating key, title, artist, year, guid and "
    "tracks before it, verified by Plex check, and undone by Undo Plex regrouping (the tracks "
    "go back to containers named as before; Plex gives them new rating keys)."
)

DETAILS: dict[str, SettingDetails] = {
    "content_class_detection": SettingDetails(
        decides=(
            "Whether and how BeatNeat recognises non-music content: comedy and film or TV "
            "clips, sound bites, radio bits, commercials, station carts and promos, TV themes, "
            "test signals, sound effects, personal recordings and spoken word. Such content gets "
            "an album, artist and metadata that group it, from the best information in the file "
            "names and data. The classifier reads folder and file names (Comedy, Sounds, Carts, "
            "TestTones; Hz, dBFS, Jingle, Answering Machine), durations (sound bites under "
            "30 s), genres and release types (Spokenword, Audiobook), and the decoded audio. "
            + _AUDIT
        ),
        options=(
            choice(
                "names_and_signal",
                "Names and the audio · Recommended",
                "Names, tags and durations first; the audio's speech share (a voice activity "
                "measure) and its test-signal shape (a pure tone, a sweep, flat noise) decide "
                "files the names leave open (ffmpeg decodes up to 40 s).",
            ),
            choice(
                "names_only",
                "Names and tags only",
                "No audio is decoded: folder and file names, durations, genres and release "
                "types decide; untagged clips without telling names stay music.",
            ),
            choice(
                "off",
                "Off",
                "Nothing is classified; the grouping rules (Non-music grouping shape to Film "
                "and TV clip credit) apply only to rows a reviewer gives content classes "
                "groupings with a class.",
            ),
        ),
        default=(
            "Names and the audio: names and tags settle most content, but untagged sound bites "
            "and half-second test-tone chirps are recognised only by their audio."
        ),
        example=(
            "'My Music/_Comedy/hello.flac' (4 s, no tags) is a sound bite by its folder and "
            "length; 'Test Tones - 1 kHz Pulse' a test signal by its name; an untagged 30. "
            "track whose audio is a logarithmic chirp a test signal by its audio; "
            "'KMNR_Carts_Track07' a radio promo by its folder."
        ),
        interactions=(
            "The groupings follow the grouping-shape rule (Non-music grouping shape), the "
            "grouping-date rule (Non-music grouping date), the comedy-genre rule (Comedy "
            "genre), the unidentified-artist rule (Unidentified sound bites), the "
            "no-artist-credit rule ([no artist] sound-effects releases), the "
            "personal-recordings rule (Personal recordings) and the clip-credit rule (Film "
            "and TV clip credit). Personal recordings are detected whatever this says "
            "(privacy first). Speech recognition of untitled clips is Speech recognition of "
            "untitled clips."
        ),
        when_to_change=(
            "Choose Names and tags only when ffmpeg is not installed or audits must not decode "
            "audio; Off to leave non-music content to reviewers entirely."
        ),
        safety=_SAFE,
    ),
    "content_grouping_shape": SettingDetails(
        decides=(
            "How non-music clips are grouped into albums. A source (a show, film, comedian, "
            "brand or station) with three or more distinct clips (Clips for a source's own "
            "album) gets its own album named '<Source> \u2013 Clips' ('Radio Bits' for radio, "
            "'Commercials' for ads), with the source as artist and album artist; a source "
            "with fewer clips shares its class's album (Comedy, Sound Bites, TV Themes) under "
            "album artist Various Artists, with the source as the track artist. Copies of one "
            "clip count once. " + _AUDIT
        ),
        options=(
            choice(
                "by_source_size",
                "By the source's clip count · Recommended",
                "A source with Clips for a source's own album distinct clips or more gets its "
                "own album; smaller sources share their class's album.",
            ),
            choice(
                "shared_albums",
                "Shared class albums only",
                "Every clip goes to its class's shared album under Various Artists (one Comedy "
                "album for every comedy clip, for example).",
            ),
            choice(
                "own_album_per_source",
                "An own album for every source",
                "Every identified source gets its own album, even with a single clip.",
            ),
        ),
        default=(
            "By the source's clip count: a show or comedian with several clips is easy to find "
            "as an album of its own, while sources with one or two clips would only scatter the "
            "library into tiny albums."
        ),
        example=(
            "The Simpsons (26 distinct clips) gets 'The Simpsons \u2013 Clips', artist and album "
            "artist The Simpsons; Caddyshack (3 clips) gets 'Caddyshack \u2013 Clips'; Austin "
            "Powers (2 clips) shares Comedy under Various Artists with artist Austin Powers."
        ),
        interactions=(
            "An unidentified clip never makes an album of its own (the unidentified-artist "
            "rule, Unidentified sound bites, wins); a personal recording goes to the private "
            "grouping (the personal-recordings rule, Personal recordings, wins); a real "
            "release's track keeps its release. The threshold is Clips for a source's own "
            "album; the dates follow the grouping-date rule (Non-music grouping date; with "
            "Shared class albums every grouping is mixed and takes no date)."
        ),
        when_to_change=(
            "Choose Shared class albums only to keep one shared album per class; An own album "
            "for every source when each show should be one Plex album however few its clips."
        ),
        safety=_SAFE,
    ),
    "content_grouping_min_clips": SettingDetails(
        decides=(
            "At the default 3, Monty Python's three distinct clips make "
            "'Monty Python \u2013 Clips', "
            "while a source with fewer, like Cheech & Chong's two, shares Comedy under Various "
            "Artists. Copies of the same clip (a sound-bite pack copied into three folders) count "
            "once. " + _AUDIT
        ),
        options=(
            level("2-50", "A source with at least this many distinct clips gets its own album."),
            level("3 (default)", "Three distinct clips make a source's own album."),
        ),
        default=(
            "3: three distinct clips are enough for a source to be worth an album of its own, "
            "while one or two stay on the shared album."
        ),
        example=(
            "Monty Python's five files hold three distinct clips (one answering-machine message "
            "three times): with 3 they make 'Monty Python \u2013 Clips'; with 4 they would share "
            "Comedy under Various Artists. Cheech & Chong's two clips share Comedy either way."
        ),
        interactions=(
            "Read only when Non-music grouping shape is By the source's clip count; "
            "unidentified clips (Unidentified sound bites) are never counted as a source."
        ),
        when_to_change="Raise it to keep small sources on the shared albums longer.",
        safety=_SAFE,
    ),
    "content_grouping_date": SettingDetails(
        decides=(
            "The date a grouping album carries. A grouping built from one source takes the "
            "year that source first appeared (a film's release year, a series' premiere "
            "year), and a mixed grouping (Comedy, Sound Bites, TV Themes, Test Tones) takes "
            "no date: a date there would be invented. A stale date on a no-date grouping is "
            "cleared (a values row's `clear`), and with the compilation-frames rule "
            "(Compilation frames on an album write) the original-date frames go with it, so "
            "Plex does not split the album by a leftover year. The source's year comes from "
            "the reviewer (`source_years`) or Wikidata (`lookup_source_years`). " + _AUDIT
        ),
        options=(
            choice(
                "source_first_year",
                "The source's first year · Recommended",
                "Own albums take their source's first year when it is known (else no date); "
                "mixed groupings take none; stale dates are cleared.",
            ),
            choice(
                "no_date",
                "No date on any grouping",
                "Every grouping album carries no date; stale dates are cleared.",
            ),
            choice(
                "keep_file_dates",
                "Each file keeps its own date",
                "Dates are left as the files have them (mixed dates split albums in Plex).",
            ),
        ),
        default=(
            "The source's first year: a grouping of one source has a real year, its source's "
            "first appearance, while any date on a mixed grouping would be invented."
        ),
        example=(
            "'The Simpsons \u2013 Clips' takes 1989 (the series premiered 1989-12-17) and "
            "'Caddyshack \u2013 Clips' 1980; Test Tones takes no date, so the dates its files "
            "carry (three different days of 2012 and 2013) are cleared."
        ),
        interactions=(
            "Clearing needs Clearing fields in values rows = Allow; the compilation-frames "
            "rule (Compilation frames on an album write) clears the original-date frames with "
            "the date. With Non-music grouping shape = Shared class albums only every "
            "grouping is mixed."
        ),
        when_to_change=(
            "Choose No date on any grouping to keep every grouping undated; Each file keeps its "
            "own date to leave dates alone."
        ),
        safety=_SAFE,
    ),
    "content_comedy_genre": SettingDetails(
        decides=(
            "By default every file tagged 'Comedy Performance' is proposed as 'Comedy', including "
            "the tracks of a comedy duo's released albums, which keep their release and get "
            "genre-only rows. The other classes take their own genre: Commercials, Radio Promos, "
            "Soundtrack (TV themes), Audio Test, Sound Effects, Personal. " + _AUDIT
        ),
        options=(
            choice("comedy", "Comedy · Recommended", "Comedy groupings take the genre 'Comedy'."),
            choice(
                "comedy_performance",
                "Comedy Performance",
                "Comedy groupings take the genre 'Comedy Performance'.",
            ),
        ),
        default=(
            "Comedy: one short genre unifies comedy clips, sound bites, radio bits and comedy "
            "releases, which 'Comedy Performance' and 'Comedy' would otherwise split."
        ),
        example=(
            "Every file tagged 'Comedy Performance' moves to 'Comedy', including the tracks of a "
            "comedy duo's released albums, which keep their release and get genre-only rows."
        ),
        interactions=(
            "A real release's comedy track takes the genre too (a genre-only row); a music "
            "track's sourced genre is never replaced."
        ),
        when_to_change=(
            "Choose Comedy Performance only when the library's comedy should keep the genre "
            "'Comedy Performance'."
        ),
        safety=_SAFE,
    ),
    "content_unidentified_artist": SettingDetails(
        decides=(
            "By default unidentified bites such as 'A Free Beer' and 'Hello?' take the artist "
            "'[unknown]' on Sound Bites, their class's shared album; Wait for Review holds such a "
            "clip to identify by listening. A clip counts as unidentified when neither its name, "
            "tags, audio nor transcript identifies its source, and its shared album depends on "
            "its class, such as Sound Bites or Comedy. An unidentified clip names no source, so "
            "it never makes an album of its own. " + _AUDIT
        ),
        options=(
            choice(
                "unknown",
                "[unknown] · Recommended",
                "The clip takes artist '[unknown]' on its class's shared album under Various "
                "Artists.",
            ),
            choice(
                "various_artists",
                "Various Artists",
                "The clip takes artist 'Various Artists' on its class's shared album.",
            ),
            choice(
                "hold",
                "Wait for Review",
                "The clip gets no row: it is held to identify by listening.",
            ),
        ),
        default=(
            "[unknown]: the artist says plainly that the source is not known, and the clip stays "
            "findable on its class's shared album without an invented source."
        ),
        example=(
            "Unidentified bites such as 'A Free Beer', 'Hello?' and 'Sleeps Till 2 O'Clock', "
            "each in several copies, stay on Sound Bites with the artist '[unknown]'."
        ),
        interactions=(
            "This rule wins over the grouping shape's own albums (Non-music grouping shape). "
            "Local speech recognition (Speech recognition of untitled clips) can name a "
            "source first."
        ),
        when_to_change="Choose Wait for Review to identify every such clip by hand.",
        safety=_SAFE,
    ),
    "content_no_artist_credit": SettingDetails(
        decides=(
            "The artist of a sound-effects release MusicBrainz credits to its placeholder "
            "'[no artist]'. By default a readable name replaces it: the release's series, else "
            "its label, as artist and album artist; album, date and cover follow the release. "
            + _AUDIT
        ),
        options=(
            choice(
                "label_or_series",
                "The series or label · Recommended",
                "Artist and album artist become the release's series, else its label.",
            ),
            choice(
                "no_artist",
                "[no artist]",
                "The release's '[no artist]' credit is kept.",
            ),
        ),
        default=(
            "The series or label: '[no artist]' is a MusicBrainz placeholder, not a name, and "
            "the series or label is the readable name the release is sold under."
        ),
        example=(
            "LaserLight Digital's Halloween Sound Effects (catalog number 21 375, 1999) and PMG's "
            "Whooo! Spooky Sounds (2003): neither records a series, so the artists are "
            "'LaserLight Digital' and 'PMG Halloween'."
        ),
        interactions=(
            "This rule wins over the release's own album credit (Album artist of a joint "
            "track credit); the genre is Sound Effects."
        ),
        when_to_change="Choose [no artist] to keep MusicBrainz's placeholder credit.",
        safety=_SAFE,
    ),
    "content_personal_recordings": SettingDetails(
        decides=(
            "What happens to personal recordings: home recordings, a family member's voice, "
            "answering-machine messages whose source cannot be settled. By default they go to "
            "the private grouping 'Personal Recordings' (album, album artist and artist; genre "
            "Personal; no date; neutral titles with no name) and are kept out of research and "
            "provider lookups (no AcoustID, MusicBrainz, Discogs or cover search; no speech "
            "recognition). A personal recording is detected by a personal folder name, the "
            "private grouping's own tags, a voice-recorder file name without readable tags, or "
            "personal words in the name. " + _AUDIT
        ),
        options=(
            choice(
                "private_grouping",
                "Private grouping · Recommended",
                "Detected recordings are kept out of research and proposed for Personal "
                "Recordings.",
            ),
            choice(
                "hold",
                "Keep out of research, wait for Review",
                "Detected recordings are kept out of research and get no row.",
            ),
            choice(
                "off",
                "Not detected",
                "No personal detection: such files are researched and grouped like any other.",
            ),
        ),
        default=(
            "Private grouping: personal recordings are private, so they are never sent to a "
            "provider and are grouped where they cannot be mistaken for music."
        ),
        example=(
            "A voice-recorder file 'UNTITLED1' (album and artist unreadable as '????', two "
            "copies) holding a home recording becomes a neutrally titled track such as 'Home "
            "Recording' in Personal Recordings; an answering-machine message whose source the "
            "evidence cannot settle goes there too."
        ),
        interactions=(
            "This rule wins over every grouping rule; research (Process To Approval, Deep "
            "Research) skips detected files and counts them (`skipped_personal_recordings`)."
        ),
        when_to_change="Choose Not detected only when the library holds no personal recordings.",
        safety=(
            "Detection never writes; a skipped file stays as it is. No name from a personal "
            "recording is put into a tag, a title or a report by BeatNeat."
        ),
    ),
    "content_clip_credit": SettingDetails(
        decides=(
            "Who a film or TV clip is credited to: by default the show or film, not the actor "
            "or character. The source comes from the file name's 'Source - Title' first, then "
            "the album artist, the artist tag and the folder. " + _AUDIT
        ),
        options=(
            choice(
                "show_or_film",
                "The show or film · Recommended",
                "The clip's artist (and its own album's album artist) is the show or film.",
            ),
            choice(
                "performer",
                "The performer the file names",
                "The artist tag (an actor, a character) is kept as the source.",
            ),
        ),
        default=(
            "The show or film: a clip is an excerpt of its show or film, so it groups with that "
            "source's other clips whoever speaks in it."
        ),
        example=(
            "'Caddyshack - Cinderella Story' tagged Bill Murray is credited to Caddyshack; "
            "'Adam Sandler - Opera Man' from Saturday Night Live to Saturday Night Live."
        ),
        interactions=(
            "This rule wins over the credited-name rule (Credited name or performer), which "
            "concerns music recordings."
        ),
        when_to_change="Choose The performer to group clips by actor or comedian.",
        safety=_SAFE,
    ),
    "content_speech_recognition": SettingDetails(
        decides=(
            "With Local faster-whisper, a transcript gives a reviewer evidence of a clip's source "
            "and title, never a tag by itself; without the add-on or a cached model, the audit "
            "reports the backend unavailable. Only clips without a usable title, classified as "
            "speech, and never personal recordings; the first 40 s, voice activity filtering on, a "
            "token cap. The backend is the optional add-on (the pyproject extra `speech`, "
            "installed with `uv sync --frozen --extra speech`); the model must be in the local "
            "model cache unless Speech model download allows a download."
        ),
        options=(
            choice("off", "Off · Recommended", "No speech recognition."),
            choice(
                "local_whisper",
                "Local faster-whisper",
                "Transcribe with faster-whisper (the speech add-on) when it is installed and "
                "the model is cached; otherwise the audit reports the backend as unavailable "
                "and content speech status names the next step.",
            ),
        ),
        default=(
            "Off: speech recognition is an optional add-on (several hundred MB of packages and a "
            "multi-GB model), enabled per computer where it is installed."
        ),
        interactions=(
            "The model is Speech recognition model; where and how it runs: Speech recognition "
            "device, Speech recognition precision, Speech recognition CPU threads, Speech "
            "model download. Machine-local: never in a settings profile."
        ),
        when_to_change=(
            "Choose Local faster-whisper on a computer where the add-on is installed (`uv "
            "sync --frozen --extra speech`; content speech status says when it is ready)."
        ),
        safety=(
            "Transcripts are evidence for a reviewer only; they never become tags by "
            "themselves, and no audio leaves this computer."
        ),
        example=(
            "An untitled spoken clip can be transcribed locally to give the content audit a "
            "clue about its source."
        ),
    ),
    "content_speech_model": SettingDetails(
        decides=(
            "The default large-v3 gives the most accurate transcripts of short, noisy clips; a "
            "smaller cached model such as medium.en, a Hugging Face repository id "
            "(Systran/faster-whisper-small) or a converted folder may replace it. Never a URL."
        ),
        options=(
            level(
                "large-v3 (default)",
                "The most accurate standard model; it must be in the local model cache.",
            ),
            level("A name or a folder", "Another cached model or a converted model folder."),
        ),
        default=(
            "large-v3: the most accurate of the standard faster-whisper models, which helps with "
            "short and noisy clips; a smaller model trades accuracy for speed."
        ),
        interactions=(
            "Read only with Speech recognition of untitled clips = Local faster-whisper; a "
            "model not cached is fetched only under Speech model download = Allow a download."
        ),
        when_to_change="Change it to use a smaller cached model for faster transcripts.",
        safety=(
            "A model that is not cached is reported unavailable unless a download is allowed; "
            "no audio leaves the computer."
        ),
        example=(
            "If the optional speech add-on already has medium.en cached, enter medium.en to use "
            "that model for English clips."
        ),
    ),
    "reviewer_values_clear": SettingDetails(
        decides=(
            "With Allow clearing, a values row from a reviewer's decision or a tranche removes the "
            "fields its `clear` names, such as a compilation's stale date, on its write, and the "
            "preview and receipt list them. Values themselves only set fields, so without `clear` "
            "a stale date on a no-date grouping cannot be removed. A clear is journaled with the "
            "field's value before (the tag before-state) and the write keeps its verified backup "
            "whatever Backup strategy says, so Undo restores it."
        ),
        options=(
            choice(
                "allow",
                "Allow clearing · Recommended",
                "A row's `clear` removes those fields from the file on its write; the preview "
                "and receipt list them (`cleared`).",
            ),
            choice(
                "refuse",
                "Refuse clearing",
                "A row with `clear` is refused; values can only set fields.",
            ),
        ),
        default=(
            "Allow clearing: the no-date groupings of the grouping-date rule (Non-music "
            "grouping date) need it to remove stale dates."
        ),
        interactions=(
            "The grouping-date rule (Non-music grouping date) clears stale dates through it; "
            "with the compilation-frames rule (Compilation frames on an album write) the "
            "original-date frames are cleared with the date. Title and artist can never be "
            "cleared."
        ),
        when_to_change="Choose Refuse clearing to allow only values that set fields.",
        safety=(
            "A field cannot be both set and cleared, nor cleared while locked; the write runs "
            "through the preview, a verified and retained backup, the tag-preservation check and "
            "Undo."
        ),
        example=(
            "If you clear a compilation's stale date in Review, the preview shows the date "
            "removal and the saved backup can restore it."
        ),
    ),
    "fingerprint_short_clip_containment": SettingDetails(
        decides=(
            "How a clip shorter than 30 s is compared with other copies. A fingerprint "
            "comparison needs 30 s of overlap, so without containment short clips are never "
            "compared. With containment a short clip is the same recording when it lies inside a "
            "longer copy (at any offset) over at least 80 % of its own length at a bit error "
            "rate of 0.15 or less. The twin, hold and identity checks of research use it; "
            "duplicate removal never does (a clip is not a copy of the full track)."
        ),
        options=(
            choice(
                "contain",
                "Containment · Recommended",
                "Short clips match a longer copy that contains them (80 % overlap).",
            ),
            choice(
                "off",
                "Off",
                "Clips under 30 s are not compared.",
            ),
        ),
        default=(
            "Containment: a trimmed copy of a track (19.8 s of a 39.8 s album track) is the same "
            "recording, yet a 30 s overlap cannot compare it."
        ),
        example=(
            "Homer's 'It Was a Very Good Beer' clip (19.8 s) lies inside the 39.8 s album track "
            "of Songs in the Key of Springfield at bit error 0.000, so it takes that release "
            "(track 33 of 39)."
        ),
        interactions=(
            "Fingerprints cover a file's first 120 s, so a clip from later in a long track is "
            "not found. Clips under 3 s are too short to fingerprint (Clips under 3 s)."
        ),
        when_to_change="Choose Off to compare only full-length copies.",
        safety=(
            "A containment match is identity evidence for research and Review; it never removes "
            "or merges a file."
        ),
    ),
    "fingerprint_too_short": SettingDetails(
        decides=(
            "What a clip shorter than 3 s, which Chromaprint cannot fingerprint ('Empty "
            "fingerprint'), is recorded as. Recorded as a failed fingerprint, it keeps Full Auto "
            "from writing the file (source recovery required)."
        ),
        options=(
            choice(
                "too_short",
                "Too short to fingerprint · Recommended",
                "The state is `too_short`: no fingerprint, no failure, and no fingerprint gate "
                "on its writes; research works from its tags and name.",
            ),
            choice(
                "failed",
                "A failed fingerprint",
                "The clip is treated as a failed fingerprint and its writes are gated.",
            ),
        ),
        default=(
            "Too short to fingerprint: a half-second test-tone chirp cannot be fingerprinted at "
            "all, and the fingerprint-failed write gate would hold it although nothing is wrong "
            "with the file."
        ),
        interactions=(
            "The state is recorded either way (migration 0077 marks earlier failures of clips "
            "under 3 s); the choice decides only whether the write gate treats it as failed."
        ),
        when_to_change="Choose A failed fingerprint to keep gating such clips.",
        safety=("Every other write gate (readable source, integrity audit, Review) still applies."),
        example=(
            "A two-second clip is recorded as Too short to fingerprint under the default choice."
        ),
    ),
    "representative_cover_keyword_overrides": SettingDetails(
        decides=(
            "The keywords a representative cover's keyword-image search uses for a source, "
            "instead of the title's literal words: 'Source = keywords' pairs separated by "
            "semicolons. Literal words can mislead: a keyword search can return flies and "
            "snakes for a clip titled 'Having Sex' and a Budvar bottle for Budweiser. Find a "
            "Representative Image also takes `keywords` per call."
        ),
        options=(
            level("Empty (default)", "Keyword images are searched by the title's own words."),
            level(
                "Pairs",
                "A source named here is searched by its keywords ('Budweiser = Budweiser neon "
                "sign; Caddyshack = golf course').",
            ),
        ),
        default="Empty: no source has keywords until a reviewer names them.",
        interactions=(
            "Applies to the keyword-image kind of Representative covers: kinds; the film and "
            "brand awareness of Representative covers: same-name acts decides which kinds a "
            "show, film or brand gets."
        ),
        when_to_change="Add a pair when a source's keyword images show the wrong subject.",
        safety=(
            "Representative covers are always pre-reviewed and never automatic by default; a "
            "keyword changes only what is searched."
        ),
        example=(
            "For a program called Harbor Lights, enter Harbor Lights = lighthouse photograph to "
            "guide the keyword search toward its subject."
        ),
    ),
    "representative_cover_same_name_acts": SettingDetails(
        decides=(
            "What a representative-cover search does when a provider's artist search finds "
            "several acts of one name. Deezer's 'South Park' artist search returns a rap duo "
            "and a country band, and its 'Caddyshack' artist is a DJ. With disambiguation only "
            "the act whose releases share the file's album or title words, or whose MusicBrainz "
            "identity matches the file's, is used; a show, film or brand (the content audit's "
            "clip, commercial and theme classes) never takes a same-named music act's album "
            "covers."
        ),
        options=(
            choice(
                "disambiguate",
                "Disambiguate same-name acts · Recommended",
                "Every exact-name act is weighed; an ambiguous match is dropped "
                "(`same_name_act_rejected`).",
            ),
            choice(
                "first_match",
                "The first match",
                "The provider's first exact-name act is used.",
            ),
        ),
        default=(
            "Disambiguate same-name acts: a provider's first exact-name act is often another act "
            "of the same name, and its album covers would be wrong for the file."
        ),
        interactions=(
            "Keyword images follow Representative covers: keywords; film and TV tie-ins still "
            "rank last under Representative covers: film or TV tie-ins."
        ),
        when_to_change=(
            "Choose The first match only to use the provider's first exact-name act without "
            "weighing the others."
        ),
        safety="Representative covers are always pre-reviewed; this changes only the candidates.",
        example=(
            "Two acts share the name Alder. The recommended choice keeps the act whose releases "
            "or MusicBrainz identity match the track."
        ),
    ),
    "plex_regroup_after_write": SettingDetails(
        decides=(
            "What happens when a written track's Plex album container still disagrees with "
            "its tags after `plex.check.resync` or a tranche's Plex step. Plex can keep each "
            "written track in its own one-track container (after album artist 'LaserLight "
            "Digital' and album 'Halloween Sound Effects' are written, for example, each "
            "track stays alone under '[unknown]'): the resync's edits do not merge containers "
            "Plex made earlier. The regroup merges the one-track containers into the album "
            "the tags name (`plex.regroup`), verified by Plex check. Plex regroup preview "
            "shows the plan first."
        ),
        options=(
            choice(
                "regroup",
                "Regroup · Recommended",
                "The resync and the tranche's Plex step merge such containers into the tags' "
                "album and verify it.",
            ),
            choice(
                "report",
                "Report only",
                "The disagreeing containers are listed (`regroup` in the resync's verification) "
                "for `plex.regroup` by hand.",
            ),
            choice("off", "Off", "Nothing is regrouped or reported."),
        ),
        default=(
            "Regroup: without it, tracks stay misfiled and albums stay split in Plex after the "
            "resync although every tag is right."
        ),
        interactions=(
            "Which containers it merges is Plex regroup scope; an absent album Plex regroup: "
            "absent album. Album duplicates across folders stay with the duplicate-album "
            "check (only same-folder splits are merged here)."
        ),
        when_to_change="Choose Report only to approve each regroup yourself.",
        safety=_PLEX_SAFE,
        example=(
            "If tracks from the same album remain in two single-track Plex containers after a "
            "resync, Regroup can place them together."
        ),
    ),
    "plex_regroup_missing_album": SettingDetails(
        decides=(
            "What the regroup does when no Plex container carries the album the tags name yet "
            "(every track sits in a container titled otherwise). A targeted scan of the folder "
            "and a refresh of its tracks let Plex create it, then the others are merged into it."
        ),
        options=(
            choice(
                "targeted_scan",
                "Targeted scan and refresh · Recommended",
                "Scan the folder and refresh its tracks, then regroup into the container Plex "
                "creates; if none appears the folder is reported with the folder round trip.",
            ),
            choice(
                "report",
                "Report only",
                "The folder is reported (`target_missing`) with the folder round trip as the "
                "manual step.",
            ),
        ),
        default="Targeted scan and refresh: the least intrusive way to let Plex create the album.",
        interactions=(
            "The folder round trip (rename the folder, let Plex scan it, rename it back) is "
            "never automated: BeatNeat does not rename library folders."
        ),
        when_to_change="Choose Report only to avoid scans during busy hours.",
        safety=_PLEX_SAFE,
        example=(
            "If no Plex album carries the new tag title yet, Targeted scan and refresh lets "
            "Plex index that folder and create the right container."
        ),
    ),
    "plex_regroup_scope": SettingDetails(
        decides=(
            "Which containers the regroup may merge into the album the tags name. By default "
            "only same-folder splits merge; albums split across folders wait until their "
            "duplicate copies are resolved."
        ),
        options=(
            choice(
                "same_folder",
                "Same folder only · Recommended",
                "Only containers whose tracks are all in the album's folder are merged.",
            ),
            choice(
                "tags_agree",
                "Wherever the tags agree",
                "Containers whose tracks' tags name the album are merged across folders.",
            ),
        ),
        default=(
            "Same folder only: a split within one folder is one album, while containers in "
            "different folders may be duplicate copies that the duplicates work must settle "
            "first."
        ),
        interactions=(
            "A container that also holds another album's tracks is never merged "
            "(`shared_container`)."
        ),
        when_to_change=(
            "Choose Wherever the tags agree for groupings deliberately spread across folders "
            "(a sound-bite pack in three folders) once their duplicates are settled."
        ),
        safety=_PLEX_SAFE,
        example=(
            "With Same folder only, containers for files in the same Coastlines folder can "
            "merge. Another copy in a second folder waits for duplicates cleanup."
        ),
    ),
    "plex_regroup_ignored_tags": SettingDetails(
        decides=(
            "What the regroup does with a track whose tags Plex did not take. Right after a "
            "write Plex can add a track with no track artist and no date, under an unrelated "
            "artist (Ice MC, Kid Ory's Creole Jazz Band) in a container titled after another "
            "act's album, and a refresh changes nothing."
        ),
        options=(
            choice(
                "move_tracks",
                "Move each track to its tags' album · Recommended",
                "Each such track is moved on its own (a reparenting edit of album, album "
                "artist, date and a differing track artist); Plex creates the album when "
                "absent, the new containers of one album and folder are merged, and Plex "
                "check verifies.",
            ),
            choice(
                "report",
                "Report only",
                "The preview and the Plex steps list the tracks (`ignored_tags_paths`); nothing "
                "is moved.",
            ),
        ),
        default=(
            "Move each track: a refresh does not make Plex take the tags, and renaming the "
            "container would misfile its other tracks, so each track goes to its own album and "
            "the container is never renamed. For example, 'I Want a New Drug' (Huey Lewis and "
            "the News, Sports, 1983-09-13) sat in Ice MC's 'Bananarama', and the container "
            "'Bloody Tourists' held Roxy Music's 'Love Is the Drug' (Siren) and Spooky Tooth's "
            "'Better by You, Better Than Me' (Spooky Two)."
        ),
        interactions=(
            "Runs under Plex regroup after writes (after `plex.check.resync` and a tranche's "
            "Plex step) and in Regrouping Plex albums; the new containers are merged within "
            "one folder (Plex regroup scope)."
        ),
        when_to_change="Choose Report only to inspect such tracks before Plex is changed.",
        safety=(
            "Only Plex's grouping changes; no media file is touched. Each move is journaled "
            "with the container and the Plex fields the track had; Undo Plex regrouping moves "
            "it back (album, album artist and date; a track artist the move set stays)."
        ),
        example=(
            "If Plex put a track on an unrelated album after a sync, the regroup can move that "
            "track to the album and artist named by its tags."
        ),
    ),
    "plex_post_scan_sweep": SettingDetails(
        decides=(
            "Whether tracks a Plex scan files under the wrong album are found and repaired, "
            "whoever started the scan. Plex gives a track it adds, or adds again after a failed "
            "hash match, a new rating key; every 5 minutes the background server checks the tracks "
            "above the newest one it checked before (`plex.post_scan_sweep`)."
        ),
        options=(
            choice(
                "automatic",
                "Check and repair automatically · Recommended",
                "Misfiled and Various Artists tracks are re-synchronized (plex.sync's "
                "per-track edits move them out of the wrong container; the emptied album "
                "disappears) and album splits regrouped, while Update mode is automatic.",
            ),
            choice(
                "report",
                "Report only",
                "The sweep checks and lists them (Plex post scan sweep preview); Plex is not "
                "changed.",
            ),
            choice("off", "Off", "No sweep; only a tool's own Plex step checks its writes."),
        ),
        default=(
            "Check and repair: a scan that another program or a person starts (of a whole "
            "folder, say) can file tracks the tool wrote under an unrelated artist (Huey Lewis's "
            "'I Want a New Drug' in Ice MC's 'Bananarama'), and no tool step would check them "
            "again."
        ),
        interactions=(
            "Repairs run only while Update mode is automatic (the re-sync engine and Plex "
            "regroup after writes); tracks whose tags Plex did not take follow Plex regroup: "
            "tags Plex ignored."
        ),
        when_to_change=(
            "Choose Report only to review a large rescan's results first; Off when another tool "
            "maintains Plex."
        ),
        safety=(
            "Only Plex's grouping changes, through the journaled re-sync and regroup; no media "
            "file is touched. The monitor runs only while the server accepts writes and runs "
            "nothing else, and never while it drains."
        ),
        example=(
            "After a Plex scan adds a track under an unrelated album, the next sweep can find "
            "it and repair its filing when automatic repair is selected."
        ),
    ),
    "stale_frames_rewrite_consolidate": SettingDetails(
        decides=(
            "What happens to the album splits Plex still shows after rewriting stale album "
            "frames rewrote written albums' stale compilation frames (Compilation frames on "
            "an album write) and refreshed Plex (the resync, with its regroup). A same-folder "
            "split whose containers share one artist and title goes to album consolidation: "
            "listed for a confirmation, or consolidated once the check confirmed it."
        ),
        options=(
            choice(
                "after_verify",
                "Consolidate after the check · Recommended",
                "The rewrite previews and executes the consolidation of the splits the check "
                "confirmed (same folder, one artist and title), journaled as every album merge. "
                "Only the folder's own containers are merged (`scope` = `same_folder`): a "
                "container of the same album in another folder waits for the duplicates pass.",
            ),
            choice(
                "confirm",
                "List them for a confirmation",
                "The rewrite's receipt names the consolidate preview (its group ids, scope "
                "`same_folder`); nothing is merged until it is confirmed.",
            ),
        ),
        default=(
            "Consolidate after the check: the most efficient choice, and still within the "
            "same-folder rule: same-folder splits merge, cross-folder groups wait for the "
            "duplicates pass."
        ),
        interactions=(
            "Splits with containers of different artists or titles go to `plex.regroup` (Plex "
            "regroup after writes); album splits across folders stay with the duplicates work "
            "(Plex regroup scope). A mixed group's other-folder containers are held whatever "
            "Duplicate albums across folders says (the rewrite asks for the same-folder "
            "scope)."
        ),
        when_to_change=(
            "Choose List them for a confirmation to look at every merge before Plex makes it."
        ),
        safety=(
            "Only Plex's grouping changes; every merge is journaled (Plex album duplicates "
            "journal) and verified; no media file is touched."
        ),
        example=(
            "After a confirmed tag fix clears old compilation flags, any split Plex containers "
            "still found for the same album can be consolidated."
        ),
    ),
}

__all__ = ["DETAILS"]
