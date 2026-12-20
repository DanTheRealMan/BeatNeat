"""Explanations of Settings > Naming: soundtrack mixes, themes albums, split singles and more.

The library-curation rules for a soundtrack mix close to the album version, an album of the
act's earlier themes, a single split between two acts, a take only on a hits collection's bonus
disc, and a soundtrack original with a later acoustic or live re-recording. Each is the default
of a setting (``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

_RESEARCH = (
    "Deep Research reads it when it ranks a recording's releases (Process To Approval, Deep "
    "Research, Process To Approval); the proposals it makes are what Review shows and what "
    "Full Auto works from. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp "
    "(`deep-v12-ac<digest>-...`), so after a change the next processing pass researches every "
    "track whose research is not settled under the new value; the default keeps the stamp. "
    "Saved research of an older research version is researched again only where these rules "
    "can change its result; Deep Research on a path applies them to any track."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_near_match_mix": SettingDetails(
        decides=(
            "Only a soundtrack or compilation copy whose Chromaprint bit error against the act's "
            "album recording is between 0.15 and 0.30 (under 0.15 it is the same recording, above "
            "0.30 another), with lengths within 8 %, is affected. Such a copy is a remix or a "
            "different mix of the album recording, not a new recording. By default it takes the "
            "album the version is closest to. " + _RESEARCH
        ),
        options=(
            choice(
                "closest_album",
                "The album it is closest to · Recommended",
                "The act's album whose recording the fingerprint is closest to leads, marked "
                "soundtrack mix close to the album version; takes the album it is closest to. The "
                "soundtrack stays an alternative in Review.",
            ),
            choice(
                "own_release",
                "Its own release",
                "The soundtrack or compilation the mix was released on keeps the lead, as research "
                "ranks it.",
            ),
            choice(
                "review",
                "Both, for Review",
                "The album and the soundtrack are both proposed and marked for Review; Full Auto "
                "does not write the album.",
            ),
        ),
        default=(
            "The album it is closest to: a different mix of the album recording is the album's "
            "song, not a new recording with a release of its own."
        ),
        example=(
            "Guns N' Roses' \"Knockin' on Heaven's Door\" from the Days of Thunder soundtrack "
            "(1990) is a different mix of the recording on Use Your Illusion II (1991): its "
            "fingerprint differs from the album copy by a bit error of about 0.2, and the lengths "
            "agree. With The album it is closest to the copy goes to Use Your Illusion II; with "
            "Its own release it stays on Days of Thunder."
        ),
        interactions=(
            "Needs a library copy of the album version with a stored fingerprint, or an "
            "AcoustID match of the album recording with a lower score; a fingerprint that "
            "matches exactly is the same recording and follows the usual rules (the "
            "soundtrack-original rule Soundtrack or compilation original, the "
            "artist-soundtrack rule Soundtrack credited to the artist, the title-song rule "
            "Title song on a composer's soundtrack). A soundtrack credited to the act "
            "(Soundtrack credited to the artist) is already the act's album. " + _STAMP
        ),
        when_to_change=(
            "Choose Its own release to keep soundtrack mixes with their soundtrack, or Both, for "
            "Review to decide each one."
        ),
        safety=_SAFE,
    ),
    "album_choice_themes_collection": SettingDetails(
        decides=(
            "Whether a themed album of the act's own recordings that collects themes the act "
            "released earlier (television and film themes, typed Album by MusicBrainz, or typed "
            "Compilation while its tracks are the act's own recordings and the file's fingerprint "
            "matches one of them) is the act's album. By default it counts as the album, so a "
            "single released before it goes to that album as any single goes to the later album; "
            "the compilation detector does not exclude it. " + _RESEARCH
        ),
        options=(
            choice(
                "album",
                "The act's album · Recommended",
                "The themed album is the act's album (marked themed album of the act's earlier "
                "themes counts as the album) and the singles rules give the single to it.",
            ),
            choice(
                "compilation",
                "A compilation",
                "The themed album is a compilation of earlier recordings: the single keeps its own "
                "release, as the compilation detector decides for other collections of earlier "
                "recordings.",
            ),
        ),
        default=(
            "The act's album: a themed album of the act's own recordings is the act's record, like "
            "any later album that collects a single."
        ),
        example=(
            'Frankie Laine\'s "Rawhide" came out as a single in 1958; his 1961 LP Hell Bent for '
            'Leather collects his western themes, "Rawhide" among them. With The act\'s album the '
            "single's copy goes to Hell Bent for Leather (1961); with A compilation it keeps the "
            "1958 single."
        ),
        interactions=(
            "The singles rule (Single later on an album) decides whether a single goes to the "
            "later album at all; a hits collection (Album that collects hits) and a "
            "repackaging EP (the repackage rule, EP or budget LP of earlier releases) stay "
            "compilations. " + _STAMP
        ),
        when_to_change="Choose A compilation to keep theme singles on their singles.",
        safety=_SAFE,
    ),
    "album_artist_split_single": SettingDetails(
        decides=(
            "The album artist of a single whose A-side is by one act and whose B-side is by "
            "another (a split single: the release credits both acts, each track its own). By "
            "default each track's own act is its album artist. " + _RESEARCH
        ),
        options=(
            choice(
                "track_act",
                "Each track's own act · Recommended",
                "Each side's album artist is its own act (marked split single; album artist the "
                "track's own act).",
            ),
            choice(
                "a_side_act",
                "The A-side act",
                "Both sides take the A-side's act as album artist.",
            ),
            choice(
                "various_artists",
                "Various Artists",
                "Both sides take album artist Various Artists, like a compilation.",
            ),
        ),
        default=(
            "Each track's own act: each side of a split single is its own act's release, so Plex "
            "files each track with that act's albums."
        ),
        example=(
            'The 1957 Decca single of "Around the World" has Victor Young and His Singing '
            "Strings on one side and another act on the other. With Each track's own act Victor "
            "Young's track keeps album artist Victor Young; with The A-side act both take the "
            "A-side's act; with Various Artists both take Various Artists."
        ),
        interactions=(
            "The plain album artist (Orchestra in the album artist) still drops an orchestra "
            "credit from the name; a duet's credit order (Duet credit order) is one act's "
            "credit, not a split. " + _STAMP
        ),
        when_to_change=(
            "Choose The A-side act or Various Artists to keep both sides of a split single under "
            "one album artist in Plex."
        ),
        safety=_SAFE,
    ),
    "album_choice_hits_bonus_disc": SettingDetails(
        decides=(
            "Crowded House's live \"Don't Dream It's Over\", out only on the bonus disc of "
            "Recurring Dream's UK edition, takes that edition as disc 2 of 2 by default, or "
            "research's first-ranked release under Research's order. The rule applies to a take, "
            "often live, that is on neither the collection's standard disc nor any other release. "
            "The edition-only rule (Song only on an edition) gives a song whose only original "
            "release is an act's own collection that collection; this rule extends it to a "
            "collection's bonus disc: that edition, with its disc number. " + _RESEARCH
        ),
        options=(
            choice(
                "bonus_disc_edition",
                "That edition and disc · Recommended",
                "The edition that carries the bonus disc leads with its own title, date, country "
                "and disc number (marked take released only on a hits collection's bonus disc "
                "takes that edition).",
            ),
            choice(
                "research_order",
                "Research's order",
                "Research's ranking stands; the disc number is the proposed release's.",
            ),
            choice(
                "review",
                "Both, for Review",
                "The bonus-disc edition is proposed and marked for Review; Full Auto does not "
                "write the album.",
            ),
        ),
        default=(
            "That edition and disc: the bonus disc is the take's only release, so that edition and "
            "disc are its album, as for a song only on an edition."
        ),
        example=(
            "Crowded House's live \"Don't Dream It's Over\" was released only on the bonus disc of "
            "the UK edition of Recurring Dream (1996). With That edition and disc the copy takes "
            "Recurring Dream, the UK edition, disc 2 of 2; with Research's order the release "
            "research ranked first stays."
        ),
        interactions=(
            "The edition-only rule (Song only on an edition) decides a song only on a special "
            "edition; the track position comes from the edition itself (Track position of an "
            "original). " + _STAMP
        ),
        when_to_change=(
            "Choose Research's order or Both, for Review to decide bonus discs yourself."
        ),
        safety=_SAFE,
    ),
    "album_choice_soundtrack_rerecording": SettingDetails(
        decides=(
            "Which album a song first released on a film or television soundtrack takes when the "
            "act later re-recorded it acoustic or live for its own album. By default the original "
            "stays on the soundtrack and the re-recording goes to its own acoustic or live album. "
            "The file's fingerprint (an AcoustID match of one of the two recordings) and its "
            "length tell them apart; when neither does, the track is held for Review. " + _RESEARCH
        ),
        options=(
            choice(
                "by_recording",
                "Each recording its own album · Recommended",
                "The original leads with the soundtrack, the re-recording with its acoustic or "
                "live album (marked soundtrack original and its re-recording told apart); a file "
                "the fingerprint and length cannot place is marked for Review.",
            ),
            choice(
                "soundtrack",
                "The soundtrack for both",
                "Both recordings take the soundtrack, the song's first release.",
            ),
            choice(
                "review",
                "Both, for Review",
                "The soundtrack and the re-recording's album are both proposed for Review.",
            ),
        ),
        default=(
            "Each recording its own album: the original and the re-recording are different "
            "recordings, each with its own first release."
        ),
        example=(
            'Black Lab\'s "Keep Myself Awake" was first released on a Buffy the Vampire Slayer '
            "soundtrack; Black Lab re-recorded it for Unplugged (2011). With Each recording its "
            "own album the original's copy stays on the Buffy soundtrack and the acoustic copy "
            "goes to Unplugged; a copy whose fingerprint matches neither and whose length fits "
            "both is held."
        ),
        interactions=(
            "The soundtrack-original rule (Soundtrack or compilation original) decides the "
            "original; an edit follows Edit's album. " + _STAMP
        ),
        when_to_change=(
            "Choose The soundtrack for both to keep every copy of the song with its soundtrack, or "
            "Both, for Review to decide each one."
        ),
        safety=_SAFE,
    ),
}

__all__ = ["DETAILS"]
