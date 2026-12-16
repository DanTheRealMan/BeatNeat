"""Explanations of Settings > Naming: the accuracy engine.

The engine's settings (``application/release_policy.AlbumChoicePolicy``, ``config.UserSettings``,
``application/accuracy_engine.py``; docs/album-choice-rules.md). Every explanation says how the
engine works, each choice's effect, one real example, and how it combines with the neighbouring
rules, the longer-take and promotional-release rules included.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

# Shared sentences.
_RESEARCH = (
    "Deep Research runs the accuracy engine once per track after it ranked the track's "
    "proposals (Process To Approval, Deep Research, Process To Approval): the engine reads "
    "the song's recordings research did not open (the file's fingerprint's recordings and the "
    "search's matching hits), keeps those of the file's own version and ranks their releases "
    "with research's own album-choice rules. Review shows the proposals and Full Auto works "
    "from them. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp "
    "(`deep-v12-ac<digest>-...`), so after a change the next processing pass researches again "
    "every track whose research is not settled under the new value; the default keeps the stamp. "
    "Not bound into the Full Auto preview."
)
_SAFE = (
    "The engine only orders, adds and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands, and the engine never reads "
    "or renames the file."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_earliest_release": SettingDetails(
        decides=(
            "Which release leads a track's proposals when research's first proposal is not the "
            "earliest release of the file's own version that qualifies under the album-choice "
            "rules, because that release sits on a recording research never opened. A reviewer's "
            "chosen album is often on such a recording. " + _RESEARCH
        ),
        options=(
            choice(
                "earliest_qualifying",
                "The earliest qualifying release · Recommended",
                "The engine's release leads when research had no proposal (a soundtrack or "
                "compilation original only when it is the file's own album of the same year), and "
                "when research's first proposal is clean while the engine's is of the same act, "
                "dated earlier at the precision both share and of no lower kind (a single or a "
                'soundtrack never replaces an artist album). It is marked "earliest qualifying '
                "release across the song's matching recordings\", with evidence naming the "
                "recordings read and research's previous first proposal, which follows it with "
                "less confidence.",
            ),
            choice(
                "research_order",
                "Research's first proposal",
                "Research's order stands and no release is added; the engine still routes "
                "flagged proposals and other versions (Version identity).",
            ),
        ),
        default=(
            "The earliest qualifying release: the file's own version is often on a recording "
            "research never opened, and with the whole engine the leading proposal agrees with the "
            "reviewer's album clearly more often."
        ),
        example=(
            "Etta James's \"The Wallflower\": the file's fingerprint names only the song's copies "
            'on the "Back to the Future" soundtrack (1985), so research proposes that '
            "soundtrack. The engine reads her 1955 recording, the original those copies reissue, "
            "and her 1955 single leads, for Review. Research's first proposal keeps the 1985 "
            "soundtrack first."
        ),
        interactions=(
            "Recordings the resolver may read bounds its MusicBrainz requests, Release the "
            "resolver moved up decides whether its choice waits for Review, and Version "
            "identity and Same performance within decide which recordings are the file's "
            "version. Every album-choice and release rule applies to the engine's ranking, so "
            '"earliest" means the earliest the rules accept: under the promotional-release '
            "rule (Promotional releases) a promotional release never counts as the first "
            "release and the first commercial one does (Bruce Springsteen's live 1975 \"Santa "
            "Claus Is Comin' to Town\", first issued on a 1980 promo single). " + _STAMP
        ),
        when_to_change=(
            "Choose research's first proposal only to compare with research without the engine's "
            "added releases."
        ),
        safety=_SAFE,
    ),
    "album_choice_earliest_release_lookups": SettingDetails(
        decides=(
            "How many MusicBrainz recordings the accuracy engine may request per track beyond the "
            "ones research opened. Recordings already in the provider cache cost nothing and are "
            "always read. Requests are made only while research's first proposal is missing, "
            "carries a release flag or a routing mark, or is not a recording the file's "
            "fingerprint names: the fingerprint's recordings first (best score first, at most 12), "
            "then the search's matching hits, each at MusicBrainz's one request per second. "
            + _RESEARCH
        ),
        options=(
            level(
                "0",
                "The cache only: research makes no extra request, and recordings the cache lacks "
                "stay unread.",
            ),
            level(
                "1-3",
                "Fewer requests and shorter research; uncached recordings beyond the budget stay "
                "unread.",
            ),
            level(
                "4",
                "The default: room for the few fingerprint recordings research usually leaves "
                "unopened.",
            ),
            level(
                "5-12",
                "More of the song's recordings are read; each request adds about a second of "
                "research.",
            ),
        ),
        default=(
            "4: room for the full search of uncached songs at a moderate cost. It raises "
            "MusicBrainz requests from about 0.5 to about 1.8 per track (about 1.3 seconds more "
            "per track), while most of the engine's gains come from recordings already cached."
        ),
        example=(
            'Etta James\'s "The Wallflower": reading her 1955 recording, which research did not '
            "open, costs nothing when the provider cache holds it and one request otherwise. At 0 "
            'an uncached 1955 recording stays unread and the 1985 "Back to the Future" '
            "soundtrack stays first; at 4 it is read and her 1955 single leads."
        ),
        interactions=(
            "Read by Earliest qualifying release, Flagged proposals and Version identity. "
            "MusicBrainz requests per second and the MusicBrainz cache duration apply to "
            "these requests. " + _STAMP
        ),
        when_to_change=(
            "Lower it when research time matters more than reach (0 reads only the cache); raise "
            "it for a library of songs with many MusicBrainz recordings."
        ),
        safety=_SAFE,
    ),
    "album_choice_earliest_release_lead": SettingDetails(
        decides=(
            "When the accuracy engine puts an earlier release ahead, as Etta James's 1955 single "
            'of "The Wallflower" over a 1985 soundtrack, Full Auto holds the track for a '
            "reviewer or applies its usual release proof. " + _RESEARCH
        ),
        options=(
            choice(
                "review",
                "Waits for Review · Recommended",
                "The moved-up release is marked \"earliest qualifying release across the song's "
                'matching recordings", and "flagged proposal routed below the earliest clean '
                'release" when it replaced a flagged one. Full Auto holds the track as '
                "`accuracy_engine_review` whatever route would approve it, also the identity route "
                "that keeps the album; Review shows the release first.",
            ),
            choice(
                "normal_gates",
                "Full Auto's usual proof decides",
                'The release is marked "moved up as the song\'s earliest qualifying release", an '
                "informational mark: Full Auto's release proof, identity and album rules decide it "
                "as they decide research's own proposals.",
            ),
        ),
        default=(
            "Waits for Review: a reviewer confirms the engine's choices first, so the engine adds "
            "no automatic write that contradicts a reviewer."
        ),
        example=(
            'Etta James\'s "The Wallflower": the engine moved her 1955 single above the 1985 '
            '"Back to the Future" soundtrack. Waits for Review keeps it for a reviewer '
            "(`accuracy_engine_review`); under Full Auto's usual proof the 1955 single is written "
            "automatically only when its single-only proof holds (a single up to Single-only song, "
            "automatic until, 1966, with release proof), else it waits for Review too."
        ),
        interactions=(
            "Another version (Version identity) and an identity the fingerprint and tags took "
            "over the file name (Fingerprint against the file name) always wait for Review, "
            "whatever this setting. Under the usual proof, Single-only song, automatic until "
            "and the compilation holds still apply. " + _STAMP
        ),
        when_to_change=(
            "Choose Full Auto's usual proof once Review has confirmed the engine's choices on this "
            "library."
        ),
        safety=_SAFE,
    ),
    "album_choice_negative_marker_routing": SettingDetails(
        decides=(
            "A proposal carrying evidence that its album is not the song's original, as Bo "
            "Diddley's 1958 LP for \"I'm a Man\", can drop below the accuracy engine's 1955 "
            "single with less confidence, or stay first. The evidence: the proposed album "
            "postdates the file's own release, collected the single much later, may follow the "
            "song's debut on the file's own compilation, comes from catalogs only or predates the "
            "recording's studio albums, carries the song as a bonus track, is a hits collection, "
            "a remake, an undated or reissue edition, or a studio release for a live or remix "
            "file. Reviewers accept such proposals only about one time in eight (postdating 5%, "
            "catalog-only 8%, bonus 10%, hits collection 4%, remake 1%). " + _RESEARCH
        ),
        options=(
            choice(
                "earliest_clean",
                "Never lead while a clean release is known · Recommended",
                "The engine's least flagged release of the file's own version leads, marked "
                '"flagged proposal routed below the earliest clean release" (for Review), and '
                "the flagged proposal follows it with less confidence. Without a cleaner release "
                "the flagged proposal stays, held by its own marks. A date the catalogs only "
                "reduce to its year does not count as a flag.",
            ),
            choice(
                "including_date_marks",
                "Also when only the date is reduced",
                "As the recommended value, and a proposal whose only mark is a date the catalogs "
                "reduce to its year or contradict (original date reduced to corroborated "
                "precision) also yields to an unmarked release. Reviewers accept such proposals "
                "about as often as unmarked ones (32% and 34%), so this moves correct albums too.",
            ),
            choice(
                "flagged_only",
                "Only the flagged-release order",
                "Only the order of research's own proposals applies (Flagged releases, "
                "Flagged releases); the engine routes no flagged proposal, while other "
                "versions and earlier releases still lead under their own settings.",
            ),
        ),
        default=(
            "Never lead while a clean release is known, without the date marks: a reduced date "
            "alone does not predict a wrong album."
        ),
        example=(
            "Bo Diddley's \"I'm a Man\": when research opened only the recording on his 1958 LP "
            '"Bo Diddley", flagged as a collection of his earlier singles, the engine reads the '
            "fingerprint's other recordings, finds the 1955 single and puts it first, marked for "
            "Review, with the LP below it. Only the flagged-release order leaves the LP first, "
            "since research's own proposals held no other release of the song."
        ),
        interactions=(
            "Flagged releases orders research's own proposals first; this setting adds the "
            "engine's releases and the routing marks. Release the resolver moved up decides "
            "whether the routed release waits for Review, and Recordings the resolver may "
            "read how far the engine looks. " + _STAMP
        ),
        when_to_change=(
            "Choose also the date marks for a library whose catalog dates are poor; choose the "
            "flagged-release order only to compare with research's own order."
        ),
        safety=_SAFE,
    ),
    "album_choice_version_identity": SettingDetails(
        decides=(
            "Whether the recording the file's AcoustID fingerprint and length name decides the "
            "file's version, so that a live take, a remix, a re-recording, a demo or a take of "
            "another length does not take the album of the original version, and the original does "
            "not take theirs. The engine keeps only recordings of the file's own version: the same "
            "version kind by their titles, MusicBrainz's release types and disambiguation, a "
            "length within Same performance within (12 seconds by default) of the file's, and a "
            "first release less than 5 years from the file's own recordings unless it is the same "
            "take. " + _RESEARCH
        ),
        options=(
            choice(
                "own_recording",
                "The file's own recording · Recommended",
                "When research's first proposal is a recording of another version, the earliest "
                "qualifying release of the file's own version leads; the other version is marked "
                '"proposal is another version than the file\'s own recording" and ranks below it '
                "(both for Review). Catalog tracks of another length, and albums only another "
                "version's recording is on, are left out of the catalog answers the engine ranks "
                "with.",
            ),
            choice(
                "research_order",
                "Research's order",
                "Every recording of the song by the act counts as the file's; another version is "
                "only caught by the live, remix and remake checks.",
            ),
        ),
        default=(
            "The file's own recording: many held tracks are doubts about the version or the "
            "length, and the recording the fingerprint and length name settles them."
        ),
        example=(
            'Marvin Gaye\'s "I Heard It Through the Grapevine": the 3:15 take is on "In the '
            'Groove" (1968), while the 5:02 take was first released on "The Big Chill" '
            "soundtrack (1983). For a file of the 5:02 take, The file's own recording leaves the "
            '3:15 recording out of the file\'s version, so "In the Groove" does not take the file '
            'and "The Big Chill" leads, for Review; Research\'s order can give the file the 1968 '
            "album."
        ),
        interactions=(
            "Same performance within bounds the length of the file's version. Edit's album at "
            "the parent album keeps a longer studio recording in an edit's version, so a "
            "radio edit still takes its parent album; the longer-take rule (Longer take, by "
            "default the take's own first release) answers the reverse case as this setting "
            "does: a longer or unedited take first released later elsewhere takes that "
            "release, not the shorter take's album. Under the file's own recording the "
            "Discogs proof (Discogs release proof) proves nothing with a Discogs release 5 or "
            "more years before the fingerprint's own recording was first released on an album "
            "or single (Perry Como's 1968 and 1982 re-recordings do not take his 1950 "
            "singles). " + _STAMP
        ),
        when_to_change=(
            "Choose research's order only to compare with research that does not tell versions "
            "apart."
        ),
        safety=_SAFE,
    ),
    "album_choice_version_tolerance_seconds": SettingDetails(
        decides=(
            'At the default 12, the Gufs\' 4:24 "Empire Records" soundtrack take and their '
            "album's 4:09 take stay two versions, while at 15 or more they are one performance "
            "and the album can take the file. The comparison is between a recording the file's "
            "fingerprint names and another recording of the song or a catalog track, since "
            "MusicBrainz often files one performance as several recordings. A recording the "
            "fingerprint names always counts when its length does not materially conflict with "
            "the file (12 seconds or 8%), and a recording within 2 seconds of it is the same take "
            "even when first released years apart. " + _RESEARCH
        ),
        options=(
            level(
                "1-8",
                "Stricter: recordings a few seconds apart count as other versions, and their "
                "albums no longer take the file.",
            ),
            level("12", "The default: the floor of research's material length tolerance."),
            level(
                "13-60",
                "Looser: more recordings count as the file's own performance and can lend it their "
                "releases.",
            ),
        ),
        default=(
            "12 seconds, the floor of research's material length tolerance: the other versions "
            "reviewers tell apart usually differ by 15 seconds or more."
        ),
        example=(
            'The Gufs\' song on the "Empire Records" soundtrack (1995): the file is the 4:24 '
            "soundtrack take, and the band's album carries a 4:09 take, 15 seconds shorter. At 12 "
            "they are two versions and the soundtrack leads for the file; at 15 or more they count "
            "as one performance and the album's take can take the file. Marvin Gaye's 5:02 \"I "
            'Heard It Through the Grapevine" and its 3:15 edit, 107 seconds apart, stay two '
            "versions at any value."
        ),
        interactions=(
            "Read only under Version identity = the file's own recording, and by the engine's "
            "version group. Keep it well below the gap between an edit and its longer or "
            "unedited take, or the longer-take rule (Longer take) loses the difference and "
            "the take merges into the shorter version. " + _STAMP
        ),
        when_to_change=(
            "Lower it for a library with many re-mixed or edited singles; raise it when "
            "MusicBrainz lengths of one performance disagree widely."
        ),
        safety=_SAFE,
    ),
    "album_choice_fingerprint_identity": SettingDetails(
        decides=(
            "Which identity research takes when the file's AcoustID fingerprint and length name a "
            "recording that its tags agree with, while its file name names another song or act. "
            "Two independent sources then agree against one. " + _RESEARCH
        ),
        options=(
            choice(
                "over_file_name",
                "The fingerprint and tags, for Review · Recommended",
                "The engine ranks the fingerprint's recording under the tags' identity; its "
                'proposal is marked "identity from the fingerprint and tags over a conflicting '
                'file name" and waits for Review (Full Auto never approves it). Without a '
                "recording the fingerprint names and the tags agree with, the file name decides.",
            ),
            choice(
                "file_name_vetoes",
                "The file name vetoes them",
                "A recording whose title or act the file name contradicts is not proposed, and the "
                "track often gets no proposal.",
            ),
        ),
        default=(
            "The fingerprint and tags, for Review: two independent sources agree against one, and "
            "a reviewer confirms it; in such cases reviewers usually name the fingerprint's "
            "recording."
        ),
        example=(
            '"Evanescence & LINKIN PARK - Wake me up inside-Copy(1).mp3" is tagged and '
            'fingerprinted as Evanescence\'s "Bring Me to Life". The fingerprint and tags '
            'proposes the album "Fallen" (2003), for Review; The file name vetoes them leaves '
            'the track without a proposal. "Manfred Mann - Lies (Through The 80\'s).mp3", a '
            'recording of Manfred Mann\'s Earth Band, likewise gets "Chance" (1980).'
        ),
        interactions=(
            "Another act or version still holds from Full Auto every other proposal whose "
            "file name names another act or song. Release the resolver moved up does not "
            "release this mark: it always waits for Review. " + _STAMP
        ),
        when_to_change=(
            "Choose the file name for a library whose file names are more reliable than its tags."
        ),
        safety=_SAFE,
    ),
}
