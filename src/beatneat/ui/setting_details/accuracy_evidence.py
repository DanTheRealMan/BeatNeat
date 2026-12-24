"""Explanations of Settings > Naming: the accuracy evidence.

Discogs release data as review-grade proof of a pre-1965 single, LP or 78 MusicBrainz lacks
(``application/discogs_proof.py``) and the performer/composer credit model
(``application/credit_model.py``); docs/album-choice-rules.md. Every explanation says how its rule
works, each choice's effect, one real example and how it combines with the neighbouring rules;
Classical artist (``credit_model_classical_artist``) is the setting of the classical-artist rule.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

# Shared sentences.
_DISCOGS_RESEARCH = (
    "Deep Research reads it after it ranks MusicBrainz's releases, when the Discogs catalog "
    "(Discogs catalog, with its token) answered the track's song (Process To Approval, Deep "
    "Research, Process To Approval). Review shows the proposals; Full Auto works from them "
    "under Discogs-only proposals."
)
_CREDIT_RESEARCH = (
    "Deep Research reads it when the file's artist tag reads as the song's composer: the "
    "composer tag (TCOM) names the artist, MusicBrainz's work relationships do, or the artist "
    "is a classical composer (Process To Approval, Deep Research, Process To Approval)."
)
_STAMP = (
    "A value other than the default changes the album-choice segment of the research stamp "
    "(`deep-v12-ac<digest>-...`), so the next processing pass researches every track whose "
    "research is not settled under the new value; the default keeps the stamp. Not bound into "
    "the Full Auto preview."
)
_SAFE = (
    "Research only proposes and labels: a proposal is written after a reviewer's approval or a "
    "proven Full Auto route, through the preview, a verified backup and Undo. A reviewer's own "
    "approval is always written as it stands, and the Discogs token is never logged or shown."
)
_FULL_AUTO = (
    "Full Auto reads it when it approves a track (its own approval and a replayed automatic "
    "approval) and binds it into the preview when it is not the default, so changing it after "
    "a preview refuses that confirmation. Review, Approve and Approve with my values are "
    "never refused by it."
)

DETAILS: dict[str, SettingDetails] = {
    "discogs_release_proof": SettingDetails(
        decides=(
            "Whether Discogs release data prove a song's original release that MusicBrainz "
            "lacks: a 1950s single or 78 and its B-side, or the act's LP that collected it "
            "(without this proof, research holds such a track because MusicBrainz has no "
            "original release of it). The proof reads the Discogs masters the catalog search found "
            "credited to the file's act: their sides and year and, within Discogs lookups per "
            "track, their tracklists and the main release's formats, label and catalog number. "
            "The earliest dated single naming the song is the proof; a release of the song more "
            "than a year before it (an EP, an LP, a single of another length) makes that single "
            "a later pressing that proves nothing, and a flagged release (unofficial, reissue, "
            "compilation, undated, another length) proves nothing either. " + _DISCOGS_RESEARCH
        ),
        options=(
            choice(
                "propose",
                "Propose the release for Review · Recommended",
                "When MusicBrainz has no release of the song as early, the Discogs single (as "
                'the album: its "A side / B side" title, its date and the act as album artist) '
                'or LP leads Review, marked "original single proven by Discogs release data", '
                "with research's proposals below it; it waits for Review unless Discogs-only "
                "proposals allows a complete proof. When MusicBrainz has the same release (title "
                "and year), or the act's later album inside the singles window, its proposal "
                "only gains Discogs' evidence.",
            ),
            choice(
                "corroborate_only",
                "Only add Discogs evidence",
                "No Discogs proposal is made; a MusicBrainz proposal of the same release (title "
                "and year) gains Discogs' evidence, marked \"Discogs release data corroborate "
                'this release".',
            ),
            choice(
                "off",
                "Off",
                "Discogs release data are not read; research proposes from MusicBrainz alone (the "
                "catalog-only album fallback stays).",
            ),
        ),
        default=(
            "Propose for Review: Discogs release tracklists are review-grade proof of records "
            "MusicBrainz lacks, and a reviewer confirms each one. Discogs-only proposals stay "
            "Review-only unless Discogs-only proposals allows them."
        ),
        example=(
            'Patti Page\'s "Tennessee Waltz": MusicBrainz knows her recording '
            'only from a 1995 compilation, while Discogs has the 1950 Mercury single "The '
            'Tennessee Waltz / Long Long Ago". Propose the release for Review offers the album '
            '"The Tennessee Waltz / Long Long Ago", 1950, album artist Patti Page, with her '
            "other 1950 pairings as alternatives; Only add Discogs evidence and Off leave "
            "research's MusicBrainz proposals as they are."
        ),
        interactions=(
            "Needs the Discogs catalog and its token. Discogs proof until, Discogs 78s, "
            "Discogs LPs and Discogs alternatives shape the proof, and the singles rule "
            "(Single later on an album, Much later album) decides when an LP takes the "
            "single's place. Under Version identity a Discogs release 5 or more years before "
            "the fingerprint's own recording first came out proves nothing (it is another "
            'performance). The promo rule (Promotional releases) keeps a Discogs "Promo" '
            "release from counting as the first release; the first commercial release counts. "
            'A Discogs single named like the act\'s album is written "<title> (single)" '
            "(Single named like an album). " + _STAMP
        ),
        when_to_change=(
            "Choose Only add Discogs evidence to keep MusicBrainz's proposals and see Discogs' "
            "dates beside them, or Off to research without Discogs release data."
        ),
        safety=_SAFE,
    ),
    "discogs_release_proof_last_year": SettingDetails(
        decides=(
            'At the default 1964, Roy Orbison\'s 1963 single "Pretty Paper / Beautiful Dreamer" '
            "on Discogs is proposed for Review, while at 1962 or earlier research keeps its "
            "MusicBrainz proposals. A later Discogs release is not proposed: from the mid-1960s "
            "MusicBrainz covers singles and albums well, and later Discogs answers are mostly "
            "reissues and compilations. " + _DISCOGS_RESEARCH
        ),
        options=(
            level(
                "1964 (default)",
                "Singles, LPs and 78s up to 1964, the pre-1965 era, can prove the song.",
            ),
            level(
                "1900-2100",
                "A later year also lets Discogs prove singles of the late 1960s and after; an "
                "earlier one limits the proof to the oldest records.",
            ),
        ),
        default=("1964: the pre-1965 singles and LPs, the years MusicBrainz most often lacks."),
        example=(
            'Roy Orbison\'s "Pretty Paper" came out in 1963 on the single "Pretty Paper / '
            'Beautiful Dreamer". At 1964 that Discogs single is '
            "proposed for Review; at 1962 or earlier it proves nothing and research keeps its "
            'MusicBrainz proposals. Patti Page\'s 1950 "Tennessee Waltz" counts at any value '
            "from 1950."
        ),
        interactions=(
            "Discogs 78s lets a 78 count whatever its year. Under the promo rule (Promotional "
            'releases) a Discogs "Promo" release never counts as the first release, whatever '
            "its year. " + _STAMP
        ),
        when_to_change=(
            "Raise it to let Discogs prove late-1960s singles MusicBrainz lacks; lower it to use "
            "Discogs only for the oldest records."
        ),
        safety=_SAFE,
    ),
    "discogs_release_proof_78s_any_year": SettingDetails(
        decides=(
            'With Discogs proof until at 1956, Little Willie Foster\'s 1957 "Crying the Blues" '
            "still proves the song when its Discogs main release is the Shellac 78, and proves "
            "nothing with the switch off. 78s were pressed in some countries into the 1960s, and "
            "the format itself marks the original era. " + _DISCOGS_RESEARCH
        ),
        options=(
            on(
                "A 78 counts as proof whatever its year; other formats stop at Discogs proof "
                "until.",
            ),
            off("A 78 counts only up to Discogs proof until, like any other release."),
        ),
        default="On: a 78 is an original-era record whatever its year.",
        example=(
            "With Discogs proof until set to 1956, Little Willie Foster's 1957 single \"Crying "
            'the Blues" / "Little Girl" still proves the song when its Discogs main release is '
            "the 78 (Shellac); with this switch off it proves nothing. At the default 1964 it "
            "counts under both values."
        ),
        interactions=(
            "Needs the main release's formats, which Discogs lookups per track read: from a "
            "master's data alone a 78 is not recognised. " + _STAMP
        ),
        when_to_change="Turn it off to apply the year limit to 78s as well.",
        safety=_SAFE,
    ),
    "discogs_release_proof_full_auto": SettingDetails(
        decides=(
            "What Full Auto does with a release only Discogs proves (provider "
            "`discogs-release-proof`). Such a proposal has no MusicBrainz recording or release, "
            "and Discogs' first year is right for most singles but not all (a first issue abroad "
            "a year early, another B-side pairing). " + _FULL_AUTO
        ),
        options=(
            choice(
                "review_only",
                "Leave them for Review · Recommended",
                "Full Auto approves nothing for the track (outcome "
                "`discogs_release_proof_review_only`); the proposal waits in Review with its "
                "Discogs evidence.",
            ),
            choice(
                "automatic",
                "Write a single whose proof is complete",
                "Full Auto writes a Discogs single when research found the proof complete (a 78 "
                "or single format, a label with catalog number, a date, the song's side and its "
                "length within Discogs length tolerance, the only single of its year, no album "
                "carrying the song), its year is no later than Single-only song, automatic "
                "until, and the file's title and act agree; Full Auto's album guards apply. "
                "Otherwise the track waits for Review (`discogs_release_proof_single_year`, "
                "`discogs_release_proof_identity`). A Discogs LP is never written automatically.",
            ),
        ),
        default=(
            "Leave them for Review: a Discogs-only proposal has no MusicBrainz recording or "
            "release behind it, so it is Review-only unless you allow it."
        ),
        example=(
            'Patti Page\'s 1950 "Tennessee Waltz": Discogs shows three 1950 pairings of the '
            "song, so its proof is not complete (not the only single of its year) and it waits "
            "for Review under both values. A single that is the only one of its year and was "
            'read in full is written under Write a single whose proof is complete, with its "A '
            'side / B side" title as the album and its date; Leave them for Review never writes '
            "it."
        ),
        interactions=(
            "Single-only song, automatic until (Single-only song, automatic until, 1966) and "
            "the compilation holds apply to the automatic write. A proof is complete only "
            "when Discogs lookups per track read the main release, so with 0 lookups nothing "
            "is written automatically."
        ),
        when_to_change=(
            "Choose the automatic write after checking a batch of Discogs proposals in Review "
            "and finding them right."
        ),
        safety=_SAFE,
    ),
    "discogs_release_proof_requests": SettingDetails(
        decides=(
            "The default 2 lookups read the earliest single's master and main release, enough for "
            "a complete proof; 4 also read its LP; 0 sends none and completes a proof only from a "
            "cached main release. Each is one request at Discogs' one per second, cached for a "
            "year; cached data cost nothing. " + _DISCOGS_RESEARCH
        ),
        options=(
            level(
                "0",
                "Only cached Discogs data are read; no request is made, and no proof is complete "
                "without a cached main release.",
            ),
            level(
                "1-6",
                "At most this many lookups per track; 2 read one single in full, 4 also its LP.",
            ),
        ),
        default=(
            "2: the earliest single's master and its main release, enough for a complete proof."
        ),
        example=(
            'Patti Page\'s "Tennessee Waltz": 2 lookups read the master of "The Tennessee '
            'Waltz / Long Long Ago" and its main release (format, label, catalog number, date). '
            "At 0 the single can still be proposed from the cached master data, but its proof is "
            "never complete and Discogs 78s cannot see its format."
        ),
        interactions=(
            "Without the main release the proof is never complete, so Discogs-only proposals "
            "stay in Review, and Discogs 78s cannot recognise a 78. " + _STAMP
        ),
        when_to_change=(
            "Raise it to read the LP too; set 0 for large batches that should not wait for Discogs."
        ),
        safety=_SAFE,
    ),
    "discogs_release_proof_length_tolerance_seconds": SettingDetails(
        decides=(
            "Agreeing lengths complete the proof Full Auto needs to write a Discogs-only "
            "proposal, so at the default 3 a single listing 2:39 against a 2:45 file goes to "
            "Review with an incomplete proof. A side more than 15 seconds or a tenth of the "
            "file's length away is another recording (a later re-recording, an edit) and proves "
            "nothing; one between the two is still proposed for Review, without the length "
            "agreement. " + _DISCOGS_RESEARCH
        ),
        options=(
            level("1-2", "Strict: only near-identical lengths agree."),
            level(
                "3-15",
                "Looser: older tracklists round lengths and transfers run a little long; 3 is "
                "the catalogs' tolerance.",
            ),
        ),
        default="3 seconds, the catalog-only album rule's tolerance.",
        example=(
            'Rusty Draper\'s 1955 single "The Shifting, Whispering Sands" lists the song at '
            "2:39 and the file runs 2:45, 6 seconds longer. At 3 the single is "
            "still proposed for Review, without the length agreement, so its proof is not "
            "complete; at 6 or more the lengths agree. A file of 4:00 would be another recording "
            "and prove nothing at any value."
        ),
        interactions=(
            "Unknown lengths neither agree nor disagree. Discogs-only proposals need the "
            "length agreement for an automatic write. " + _STAMP
        ),
        when_to_change="Raise it when Discogs' rounded lengths reject the right sides.",
        safety=_SAFE,
    ),
    "discogs_release_proof_albums": SettingDetails(
        decides=(
            "When an LP whose Discogs tracklist lists the song is proposed as its album. The "
            "singles rule (Single later on an album) gives a single that later appeared on "
            "the act's album that album; Discogs files 1950s LPs that collected earlier "
            "singles like any album, so an LP dated before every single may be such a "
            "collection. " + _DISCOGS_RESEARCH
        ),
        options=(
            choice(
                "after_single",
                "After the act's proven single · Recommended",
                "The LP is proposed only when Discogs also proves the act's single and the LP "
                "came no more than Much later album years after it, with the single beside it as "
                "an alternative; an LP dated before every single means Discogs cannot order the "
                "releases, and the song gets no Discogs proposal.",
            ),
            choice(
                "any_tracklist",
                "Any LP whose tracklist lists the song",
                "The earliest such LP is proposed also without a proven single and before one, "
                "with the single beside it when there is one.",
            ),
            choice(
                "singles_only",
                "Singles only",
                "No LP is proposed; the single is the proof (an LP is never its later album here).",
            ),
        ),
        default="After the act's proven single: the singles rule, read in Discogs' own order.",
        example=(
            'Jack Scott\'s "My True Love" came out on the 1958 single "Leroy / My True Love" '
            'and on his 1958 Carlton LP "Jack Scott". After the act\'s proven '
            'single and Any LP propose the LP "Jack Scott", 1958, with the single beside it; '
            'Singles only proposes the single "Leroy / My True Love". Had the LP been dated '
            "before every single, only Any LP would propose it."
        ),
        interactions=(
            "Single later on an album and Much later album decide the window; under the "
            "original single, Discogs proposes the single. The repackage rule (EP or budget "
            "LP of earlier releases) treats an LP Discogs calls a compilation, or a budget LP "
            "that only repackages earlier recordings, as a compilation, never the song's "
            'album (The Diamonds\' "The Stroll" on the 1959 budget Wing LP "America\'s Famous '
            'Song Stylists"). ' + _STAMP
        ),
        when_to_change=(
            "Choose any LP when Discogs' LPs of an era are trustworthy originals; singles only "
            "to keep every Discogs proposal a single."
        ),
        safety=_SAFE,
    ),
    "discogs_release_proof_alternatives": SettingDetails(
        decides=(
            "The most Discogs proposals offered together for one track: the chosen single or LP "
            "first, then the other singles of the song's first year (another B-side pairing, "
            "another country) or the single beside its LP. " + _DISCOGS_RESEARCH
        ),
        options=(
            level("1", "Only the chosen release is offered."),
            level("2-5", "Up to this many Discogs proposals, the chosen one first."),
        ),
        default="3: the chosen release and two alternatives.",
        example=(
            'Patti Page\'s "Tennessee Waltz" came out in 1950 on three pairings: "The '
            'Tennessee Waltz / Long Long Ago" (chosen, its A side first), "The Tennessee Waltz / '
            'All My Love" and "Boogie Woogie Santa Claus / The Tennessee Waltz". At 3 all three '
            'are offered, marked "several Discogs singles of the song in its first year"; at 1 '
            "only the chosen one."
        ),
        interactions=(
            "Several singles of one year are marked for Review, so such a proof is never "
            "complete (Discogs-only proposals). " + _STAMP
        ),
        when_to_change="Lower it for a shorter Review list; raise it for crowded first years.",
        safety=_SAFE,
    ),
    "discogs_release_proof_cover": SettingDetails(
        decides=(
            "Where the cover of a Discogs proposal comes from when artwork discovery runs for "
            "it (the cover search, Full Auto, Review): the Discogs release's or master's own "
            "images (a 78's label scan, a single's picture sleeve), which Discogs' artwork "
            "policy permits, beside the usual discovery."
        ),
        options=(
            choice(
                "discogs_images",
                "Its Discogs release's images · Recommended",
                "The release's primary image is offered first, then the usual discovery's "
                "covers; the ranking and every image check apply.",
            ),
            choice(
                "off",
                "The usual discovery only",
                "Only the usual discovery (the Discogs single search and the stores) offers "
                "covers.",
            ),
        ),
        default="Its Discogs release's images: the release proven is the cover's release.",
        example=(
            'For Patti Page\'s 1950 single "The Tennessee Waltz / Long Long Ago", artwork '
            "discovery first offers that Discogs release's primary image (the 78's label scan or "
            "the single's sleeve); The usual discovery only offers the store and single-search "
            "covers, often a later reissue's."
        ),
        interactions=(
            "Needs the Discogs catalog and its token; Discogs single releases still searches "
            "the song's other pressings."
        ),
        when_to_change="Choose the usual discovery when Discogs' scans are not wanted.",
        safety=(
            "A cover is embedded only after a reviewer's choice or Full Auto's own approval, "
            "through the preview, a verified backup and Undo; only HTTPS Discogs image URLs are "
            "read."
        ),
    ),
    "credit_model_composer_artist": SettingDetails(
        decides=(
            'A file tagged "Frank Churchill - Baby Mine" whose fingerprint names Betty Noyes\' '
            "recording either gets artist Noyes and composer tag Churchill, has proposals "
            "crediting Churchill held for Review, or is searched as Churchill's own. Tags that "
            'name a composer or songwriter instead of the performer, as in "John Kander - Cell '
            'Block Tango", are a common cause of review holds. The performer is the artist '
            "credit of the recordings the file's AcoustID fingerprint names whose title is the "
            "song's and whose length is within Performer length tolerance of the file's. No such "
            "recording may be credited to the tagged artist (then the tag names a "
            "singer-songwriter and stays), and one performer must stand out. " + _CREDIT_RESEARCH
        ),
        options=(
            choice(
                "propose_performer",
                "Propose the performer the fingerprint names · Recommended",
                "The performer's recording is opened and proposed with the performer as artist "
                'and the tagged composer in the composer field, marked "artist tag names the '
                "composer; the fingerprint's recording names the performer\"; MusicBrainz's "
                "recordings credited to the composer that the fingerprint does not name are left "
                "out, and a proposal still crediting the composer is held for Review.",
            ),
            choice(
                "report_only",
                "Hold proposals crediting the composer",
                "No performer is proposed; a proposal that credits the composer while the "
                "fingerprint names other performers is held for Review.",
            ),
            choice(
                "off",
                "Off",
                "The tag artist is taken as the performer, and research searches that name's "
                "recordings.",
            ),
        ),
        default=(
            "Propose the performer: the performer and the composer are credited apart, each in "
            "its own tag, as the fingerprint's recording shows."
        ),
        example=(
            'A file tagged "Frank Churchill - Baby Mine" (Dumbo, 1941) whose fingerprint names '
            "Betty Noyes' recording: Propose the performer gives artist Betty Noyes, composer "
            "tag Frank Churchill and the album the album rules choose for that recording, for "
            "Review; Hold proposals crediting the composer only holds proposals credited to "
            "Frank Churchill; Off researches the file as Frank Churchill's own. Joey Deluxe's "
            '"Undercover" on Godzilla: The Album keeps his credit, since the fingerprint names '
            "his own recording on that album."
        ),
        interactions=(
            "Classical artist writes the artist of a classical recording, Composer field the "
            "composer tag; Work relationships and More composers find the cue, and Performer "
            "length tolerance the performer. The album artist stays the album rules' (the "
            "soundtrack-credit rules Soundtrack credited to composers, Soundtrack credited to "
            "several names and Film soundtrack by one composer), and Featured-artist credit "
            "applies. The accuracy engine stands aside for a file whose performer this model "
            "chose. " + _STAMP
        ),
        when_to_change="Choose Off when your library tags composers as artists on purpose.",
        safety=_SAFE,
    ),
    "credit_model_classical_artist": SettingDetails(
        decides=(
            "How a classical recording is credited when its artist tag names its composer: a "
            "composer of the built-in list of 138 (Schubert, Mozart, Johann Strauss II ...) or "
            "one of More composers. Research proposes the performer the file's AcoustID "
            "fingerprint names (a singer, an ensemble, an orchestra and its conductor) when one "
            "stands out within Performer length tolerance, and this setting decides the artist "
            "that proposal writes; the album artist follows that artist when the album is "
            "written, as for any artist album. " + _CREDIT_RESEARCH
        ),
        options=(
            choice(
                "performer",
                "The performer · Recommended",
                "The artist is the performer credit of the recording the fingerprint names, as "
                "MusicBrainz credits it (an accompanist or a conductor included when the credit "
                "names them), and the album artist follows it; the composer moves to the "
                "composer tag (Composer field). A soundtrack or compilation original keeps the "
                "album artist the album rules give it. A proposal that still credits the "
                "composer is held for Review, marked \"proposal credits the song's composer as "
                'its performer".',
            ),
            choice(
                "composer",
                "The composer",
                "The artist stays the composer and the album artist follows it; the performer's "
                "recording still decides the album and date, and the composer tag still takes "
                "the composer. A proposal credited to the composer is held only when the "
                "fingerprint names performers.",
            ),
            choice(
                "composer_performer",
                '"Composer; performer"',
                'The artist is "composer; performer" (Johann Strauss II; Wiener Philharmoniker) '
                "and the album artist follows it; album, date and composer tag as for the "
                "performer.",
            ),
        ),
        default=(
            "The performer: a classical recording is released under its performer or orchestra, "
            "so the artist and album artist are the performer or orchestra as released, and the "
            "composer goes in the composer tag; the alternatives are the composer as artist, or "
            '"Composer; Performer".'
        ),
        example=(
            'A file tagged "Franz Schubert - Du bist die Ruh, D. 776" whose fingerprint names '
            "Janet Baker's recording with Geoffrey Parsons at the piano, on \"Dame Janet Baker "
            'Sings Popular Schubert Songs" (1981). The performer writes artist and album artist '
            '"Dame Janet Baker, Geoffrey Parsons", MusicBrainz\'s credit of that recording, and '
            'composer "Franz Schubert"; The composer writes artist and album artist "Franz '
            'Schubert" on the same album; "Composer; performer" writes "Franz Schubert; Dame '
            'Janet Baker, Geoffrey Parsons". Each waits for Review by default.'
        ),
        interactions=(
            "Composer as the artist must propose performers for this setting to re-credit "
            "anything: under its hold value nothing is re-credited and proposals credited to "
            "the composer are held as described above, and under Off nothing changes. "
            "Composer field decides whether the composer joins the composer tag, and "
            "Performer proposals whether Full Auto writes the result; Full Auto keeps the "
            "file's album, so there the album artist follows the performer only when it "
            "repeated the old artist tag. Featured artist as album artist drops only a "
            '"feat." or "with" guest from the album artist, so an accompanist the credit '
            "joins with a comma stays. " + _STAMP
        ),
        when_to_change=(
            "Choose the composer to file classical recordings under their composers, or "
            '"Composer; performer" to keep both names in the artist tag.'
        ),
        safety=_SAFE,
    ),
    "credit_model_composer_field": SettingDetails(
        decides=(
            "The composer field (TCOM) a credit-model proposal writes: the tagged artist, the "
            "song's composer, joins the file's composers, or the file's composer field "
            "stays. " + _CREDIT_RESEARCH
        ),
        options=(
            choice(
                "move_artist",
                "The tagged composer joins it · Recommended",
                "The composer field is the file's composers with the tagged artist added when "
                'missing: an empty field becomes "Frank Churchill", "Ned Washington" becomes '
                '"Ned Washington/Frank Churchill", and a field that already names him stays.',
            ),
            choice(
                "keep_current",
                "Keep the file's composer field",
                "The composer field stays as the file has it; an empty one keeps the composer a "
                "catalog gave research, if any, so the tagged composer's name can leave the file "
                "with the artist tag.",
            ),
        ),
        default=(
            "The tagged composer joins it: the composer is kept, in the composer tag, as the "
            "classical-artist rule (Classical artist) asks for classical recordings."
        ),
        example=(
            '"Frank Churchill - Baby Mine" with an empty composer tag: The tagged composer joins '
            'it writes composer "Frank Churchill" beside the performer Betty Noyes; Keep the '
            'file\'s composer field leaves it empty. "Franz Schubert - Du bist die Ruh, D. 776" '
            'gets composer "Franz Schubert" the same way.'
        ),
        interactions=(
            "Applies only to credit-model proposals, under every Classical artist value. " + _STAMP
        ),
        when_to_change="Keep the field when your composer tags are curated by hand.",
        safety=_SAFE,
    ),
    "credit_model_full_auto": SettingDetails(
        decides=(
            'What Full Auto does with a credit-model proposal (marked "artist tag names the '
            "composer\"). The performer comes from the fingerprint's recording, while the tags "
            "and often the file name credit the composer, so the change is a "
            "re-credit. " + _FULL_AUTO
        ),
        options=(
            choice(
                "review_only",
                "Leave them for Review · Recommended",
                "Full Auto approves nothing for the track (outcome `credit_model_review_only`); "
                "Review shows the performer proposal.",
            ),
            choice(
                "automatic",
                "Write the performer and composer",
                "Full Auto writes the performer as artist and the composer field, keeping the "
                "file's album, date, genre, producer and publisher (the album choice stays "
                "Review's) and the title when it is in doubt; the album artist follows the "
                "performer only when it repeated the old artist tag, and a different one "
                "(Various Artists) is kept. A kept album that is a compilation series holds the "
                "track.",
            ),
        ),
        default="Leave them for Review: performer proposals are confirmed by a reviewer.",
        example=(
            "Under the automatic value most performer credits are clear, written with the album "
            'and date kept. Some are debatable: "Georgia Bill - Georgia '
            'Rag" (artist and composer tags "Georgia Bill") would be credited to Blind Willie '
            "McTell, the same man under his 1931 recording name; Leave them for Review keeps "
            "such a case for a reviewer."
        ),
        interactions=(
            "A proposal crediting the composer as its performer is always held "
            "(`credit_model_composer_as_performer`). Classical artist and Composer field "
            "decide what the automatic write puts in the artist and composer tags."
        ),
        when_to_change="Choose the automatic write after checking a batch in Review.",
        safety=_SAFE,
    ),
    "credit_model_work_lookups": SettingDetails(
        decides=(
            "Whether MusicBrainz's work relationships (composer, lyricist, writer) of the "
            "recordings the fingerprint names tell that the tagged artist is the song's composer "
            "when the tags do not. One lookup per recording "
            "(`inc=work-rels+work-level-rels+artist-rels`), cached like MusicBrainz's other "
            "lookups. " + _CREDIT_RESEARCH
        ),
        options=(
            choice(
                "cached_only",
                "When cached · Recommended",
                "Cached work relationships are read; none is requested, so until requests fill "
                "the cache the cue comes from the tags and the classical composers.",
            ),
            choice(
                "fetch",
                "Also request them",
                "At most two lookups per track, at MusicBrainz's one request per second, for "
                "recordings of the song the fingerprint names.",
            ),
            choice(
                "off",
                "Never",
                "Only the composer tag, the classical composers and More composers count.",
            ),
        ),
        default="When cached: no extra MusicBrainz requests by default.",
        example=(
            '"Frank Churchill - Baby Mine" without a composer tag: Churchill is no classical '
            'composer, so only the work relationships of "Baby Mine" (music by Frank Churchill, '
            "lyrics by Ned Washington) tell that the tag names its composer. Also request them "
            "reads them and proposes the performer; When cached does so only when they are "
            "already cached; Never leaves the file credited to Frank Churchill."
        ),
        interactions=(
            "MusicBrainz requests per second paces the requests; Composer as the artist "
            "decides what the cue leads to. " + _STAMP
        ),
        when_to_change="Choose to request them when composer tags are missing in your files.",
        safety=_SAFE,
    ),
    "fill_missing_disc_titles": SettingDetails(
        decides=(
            "For an album with several discs, Apply and Full Auto fill an empty disc title "
            "when the saved MusicBrainz track list for the approved release names that disc. "
            "The recording, disc and track must match. "
            "Full Auto adds the title only when it writes other tag changes."
        ),
        options=(
            on("Add a verified title to an empty disc title field."),
            off("Leave disc titles alone."),
        ),
        default="Off. Portable profiles include this choice.",
        example='Disc 2 of a box set can have the title "Night takes".',
        interactions=(
            "Apply uses saved research. A missing or incomplete track list leaves the field "
            "empty. Only research you start can refresh one old page for the first choice. "
            "This works for MP3 and MP2 with new or existing ID3v2.3 or ID3v2.4 tags, "
            "FLAC, Ogg Vorbis, Opus, Monkey's Audio, M4A and MP4."
        ),
        when_to_change="Turn on to keep the names of individual discs in box sets.",
        safety=(
            "Changing the album or disc can remove its old title, including one you entered. "
            "The preview shows a verified replacement or an empty field. "
            "Older tags and conflicting titles stay. Fill only adds missing titles. "
            "Undo needs a retained original. With Database history only, you cannot undo "
            "this change."
        ),
    ),
    "classical_work_tags": SettingDetails(
        decides=(
            'Turned on, Apply shows three rows, such as "Piano Suite", "Andante" and movement '
            "2, when cached MusicBrainz work relationships prove one numbered movement; Full "
            "Auto, unnumbered works and WMA leave these tags alone. The relationships used are "
            "the approved recording's."
        ),
        options=(
            on("Show the three fields in Apply when the cache proves a single numbered movement."),
            off("Keep the file's existing work and movement tags."),
        ),
        default="Off. The setting is included in portable profiles.",
        example='An Apply can show "Piano Suite", "Andante" and movement 2 on three rows.',
        interactions=(
            "This uses evidence already cached by research. Apply never contacts MusicBrainz "
            "for these fields. Full Auto, unnumbered works and WMA leave these tags alone."
        ),
        when_to_change="Enable if your player groups classical recordings by work and movement.",
        safety="The exact values require confirmation, and Undo restores the verified backup.",
    ),
    "fill_missing_conductor": SettingDetails(
        decides=(
            "Manual Apply and Fill can add a conductor when saved MusicBrainz research "
            "names exactly one conductor for the approved recording."
        ),
        options=(
            on("Offer the confirmed name when the conductor field is empty."),
            off("Leave the conductor field alone."),
        ),
        default="Off. You can turn it on independently of Classical work tags.",
        example=(
            "Two recordings of the same symphony have different conductors. You approved "
            "the one conducted by Mira Vale. Only that recording can supply her name."
        ),
        interactions=(
            "No linked work or movement number is required. Full Auto leaves the field alone. "
            "Later, Fill can use a Full Auto approval if a fingerprint or a track on the "
            "approved release proves the exact recording. Select Only songs I approved myself "
            "to exclude those songs. Apply and Fill make no new requests."
        ),
        when_to_change="Turn it on to tell performances of the same work apart by conductor.",
        safety=(
            "Review the name before confirming. Existing values stay in place. Missing or "
            "conflicting credits leave the field alone. Choose full backups for Undo."
        ),
    ),
    "fill_missing_orchestra": SettingDetails(
        decides=(
            "Manual Apply and Fill can add the orchestra when saved MusicBrainz research "
            "names exactly one performing orchestra for the approved recording."
        ),
        options=(
            on("Offer the confirmed orchestra when the orchestra field is empty."),
            off("Leave the orchestra field alone."),
        ),
        default="Off. You can turn it on independently of the conductor and the soloists.",
        example=(
            "You approved the recording by the Lumen Harbor Orchestra. Only that recording "
            "can supply its name. MP3 files get it in TXXX:ORCHESTRA, FLAC, Ogg and Opus in "
            "ORCHESTRA."
        ),
        interactions=(
            "It uses the same saved research and the same recording proof as the conductor. "
            "Full Auto leaves the field alone. Fill can use a Full Auto approval if a "
            "fingerprint or a track on the approved release proves the exact recording. "
            "Select Only songs I approved myself to exclude those songs. Apply and Fill make "
            "no new requests. Research conductors looks up the orchestra at the same time."
        ),
        when_to_change="Turn it on to tell performances of the same work apart by orchestra.",
        safety=(
            "Review the name before confirming. Existing values stay in place. Two "
            "orchestras or another field that already names one leave the field alone. "
            "Choose full backups for Undo."
        ),
    ),
    "fill_missing_soloists": SettingDetails(
        decides=(
            "Manual Apply and Fill can add the soloists of a classical recording, each with an "
            "instrument or voice, when saved MusicBrainz research credits them on the approved "
            "recording."
        ),
        options=(
            on("Offer the confirmed soloists when the musician credits are empty."),
            off("Leave the musician credits alone."),
        ),
        default="Off. You can turn it on independently of the conductor and the orchestra.",
        example=(
            'A violin concerto gets "Ana Vale (violin)". FLAC, Ogg and Opus files get one '
            "PERFORMER value per soloist, MP3 files with ID3v2.4 a musician-credits list "
            "(TMCL)."
        ),
        interactions=(
            "It uses the same saved research and the same recording proof as the conductor. "
            "Only a classical recording gets soloists: the research names a conductor or an "
            "orchestra, or a work by a classical composer (built in, or in More composers). "
            "A pop or rock song keeps its musician credits out. "
            "MP3 files with ID3v2.3 tags get no soloists: that version has no musician-credits "
            "field. Full Auto leaves the credits alone. Select Only songs I approved myself to "
            "exclude Full Auto approvals in Fill. Apply and Fill make no new requests."
        ),
        when_to_change="Turn it on when your player shows performers with their instruments.",
        safety=(
            "Review the names before confirming. Existing credits stay in place. Choirs, bands "
            "and other groups are left out. Choose full backups for Undo."
        ),
    ),
    "credit_model_length_tolerance_seconds": SettingDetails(
        decides=(
            'At the default 3, a 4:30 file matches Janet Baker\'s 4:28 "Du bist die Ruh" and can '
            "be credited to her, while a 4:33 file needs a tolerance of 5. Of several performers "
            "within it, the one closest to the file's length is chosen only when no other comes "
            "within 2 seconds of it; otherwise the credit stays unresolved and proposals "
            "crediting the composer are held. " + _CREDIT_RESEARCH
        ),
        options=(
            level("1-2", "Strict: only near-identical lengths name the performer."),
            level(
                "3-15",
                "Looser: tolerates rounding and different masterings, but more performers compete.",
            ),
        ),
        default="3 seconds, the catalog-only album rule's tolerance.",
        example=(
            "Janet Baker's recording of Schubert's \"Du bist die Ruh\" runs 4:28 on MusicBrainz. "
            "A file of 4:30 matches it at 3 seconds; a file of 4:33 needs 5. Had another "
            "singer's recording the fingerprint names run 4:29, the two would be within 2 "
            "seconds of each other and the credit would stay unresolved."
        ),
        interactions=(
            "Unknown lengths count as agreeing. Discogs length tolerance is the Discogs "
            "proof's own. " + _STAMP
        ),
        when_to_change="Lower it when classical performances of similar length get confused.",
        safety=_SAFE,
    ),
    "credit_model_composer_names": SettingDetails(
        decides=(
            "Extra composer names, comma-separated, that the credit model reads like the "
            "built-in classical composers: an artist tag naming one of them reads as the song's "
            "composer, and Classical artist decides its credit. " + _CREDIT_RESEARCH
        ),
        options=(
            level(
                "Empty",
                "Only the composer tag, work relationships and the built-in list of 138 "
                "classical composers.",
            ),
            level("Names", "At most 64 names, each 1-80 characters and named once."),
        ),
        default="Empty: the built-in list covers the classical repertoire's composers.",
        example=(
            'Scott Joplin is not on the built-in list. With "Scott Joplin" added, a file tagged '
            '"Scott Joplin - The Entertainer" whose fingerprint names Marvin Hamlisch\'s '
            "recording from The Sting (1973) is proposed with artist Marvin Hamlisch and "
            "composer Scott Joplin; left empty, the file stays credited to Scott Joplin unless "
            "its composer tag or MusicBrainz's work relationships name him as the composer."
        ),
        interactions=("Classical artist treats these as classical composers. " + _STAMP),
        when_to_change="Add a light-classical or film composer your tags credit as the artist.",
        safety=_SAFE,
    ),
}
