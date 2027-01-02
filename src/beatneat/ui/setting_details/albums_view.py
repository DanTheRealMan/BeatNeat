"""Explanations of Settings > Covers and art > Albums view: the Albums view's Small cover
threshold, how
it tells a live show, and (0.8.17) the main cover Use the album's main cover writes and
whether compilation albums count as Mixed covers, and (0.8.19) whether a tie is offered for
the user's pick.

The Albums view (Library's Tracks | Albums switch) flags albums whose covers need attention. Small
cover comes from the cover facts (each track's picture size); a live show's cover is the show's
poster when one exists, so its shape is never flagged and its Why sentence says so.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "albums_small_cover_min_pixels": SettingDetails(
        decides=(
            "When the Albums view calls an album's cover small. The album's cover is the "
            "picture most of its tracks embed (when two pictures are equally common, the "
            "larger one); it is Small cover when its shorter side is under this many pixels. "
            "The sizes come from the cover facts, read once per track in the background, so "
            "the Small cover filter stays disabled until they are read. The Needs attention "
            "filter includes Small cover albums once the facts exist, and the Albums list "
            "reports the same state. It is a setting of its own: Reviewed covers: preferred "
            "minimum size decides what the writer accepts, this one only what the Albums view "
            "flags. Review uses the same size for the Small label in the album cover chooser."
        ),
        options=(
            level(
                "50-299 px",
                "Only the smallest covers are flagged: a 240 px scan is Small cover at 250 px, "
                "a 300 px cover is not.",
            ),
            level(
                "300-3,000 px",
                "An album whose cover is shorter than this on its shorter side is Small cover; "
                "a higher value flags more albums (at 600 px every 500 px cover too).",
            ),
        ),
        default=(
            "300 px: under 300 pixels a cover looks blurred where Plex and players scale it up, "
            "while most original covers and the Cover Art Archive's renditions are 500 pixels "
            "or more."
        ),
        example=(
            "An album whose tracks embed a 240 x 240 scan is Small cover at 300 px and its Why "
            "sentence says 240 px; at 200 px it is not flagged. A live show's portrait poster "
            "of 600 x 900 is never small at 300 px, and its shape is never flagged."
        ),
        interactions=(
            "Albums view: live shows never flags a poster for its shape; the size still "
            "counts. The cover facts' own read decides which tracks have sizes; the details "
            "panel says how many of an album's tracks were read."
        ),
        when_to_change=(
            "Raise it (to 500 or 600 px) to find covers worth upgrading on a large screen or a "
            "television; lower it to see only the smallest thumbnails."
        ),
        safety=(
            "It only decides what the Albums view flags. It never writes a cover: every cover "
            "is written through Write a cover or Review, with the write confirmation, a "
            "verified backup and Undo."
        ),
    ),
    "albums_live_show_detection": SettingDetails(
        decides=(
            "How the Albums view tells that an album is a live show. A live show's cover is "
            "the show's poster if one exists, otherwise the act's closest album cover (the "
            "poster rule): the view never flags a poster for its shape, and the album's Why "
            "sentence says so. the Albums list reports `live_show` by the same choice."
        ),
        options=(
            choice(
                "genre",
                "Genre Live Performance · Recommended",
                "An album is a live show when most of its tracks carry the genre Live "
                "Performance (a common convention for live recordings).",
            ),
            choice(
                "title_pattern",
                "Date and venue in the title",
                "An album is a live show when its title names a date and a venue "
                '("1977-05-08: Barton Hall", "Cornell, 1977-05-08") or a concert ("Live at '
                '...", "MTV Unplugged"), as the album rules recognise them.',
            ),
            choice(
                "either",
                "Either of the two",
                "The genre or the title makes an album a live show.",
            ),
            choice(
                "off",
                "Off",
                "No album is treated as a live show; every cover is judged the same way.",
            ),
        ),
        default=(
            "Genre Live Performance: your live recordings carry that genre, while a title alone "
            "can be a studio album named after a date or a place."
        ),
        example=(
            '"Live at the Orpheum, 1988-03-12" with 17 tracks of genre Live Performance is a '
            "live show by genre and by title. A bootleg tagged genre Rock whose title is "
            '"Cornell, 1977-05-08" is one only with Date and venue in the title or Either.'
        ),
        interactions=(
            "Albums view: Small cover threshold (Albums view: small cover) still applies to a "
            "live show's cover: only its shape is never flagged."
        ),
        when_to_change=(
            "Choose Date and venue in the title or Either if your live recordings do not carry "
            "the Live Performance genre; Off if you want no exception for posters."
        ),
        safety=(
            "It only changes what the Albums view says about an album. It never writes a tag, a "
            "cover or a file."
        ),
    ),
    "mixed_covers_main_cover": SettingDetails(
        decides=(
            "Which picture Use the album's main cover writes to a Mixed covers album's odd "
            "tracks (the Albums view's details panel and selection bar, the mixed album "
            "covers plan, preview and confirmation). The album's tracks' pictures are grouped "
            "as the Mixed covers filter groups them (the same bytes, or the same picture "
            "re-encoded or resized), and one group is the album's main cover. Its largest "
            "rendition that the album's own files carry is written, read from that file: no "
            "provider is asked. Tracks whose cover is a stand-in never vote; when the "
            "candidates tie, Mixed covers: ties decides (you pick in the pre-review, by "
            "default)."
        ),
        options=(
            choice(
                "most_tracks",
                "The picture most tracks carry · Recommended",
                "The picture carried by most of the album's tracks, wherever they sit: an album "
                "of nine tracks with eight on one picture takes that picture.",
            ),
            choice(
                "album_folder",
                "The picture of the album's main folder",
                "The picture most tracks carry inside the folder that holds most of the album's "
                "tracks: copies elsewhere (a device backup, a compilation's folder) do not vote. "
                "When two folders hold the same number of tracks, the album is left alone.",
            ),
        ),
        default=(
            "The picture most tracks carry: in a typical library most Mixed covers albums "
            "have one odd track whose file still carries a compilation's, soundtrack's or "
            "iPod backup's picture, while the album's own tracks agree."
        ),
        example=(
            "Glasshouse has nine tracks in Albums\\Juniper Vale\\Glasshouse carrying the "
            "album's sleeve, and one track tagged Glasshouse in Device Backups whose file still "
            "carries a Summer Hits compilation sleeve. Both choices take the sleeve and offer "
            "the one odd track. If the album folder held three tracks on the compilation sleeve "
            "and five loose copies elsewhere carried the album's sleeve, The picture most tracks "
            "carry takes the album's sleeve and The picture of the album's main folder the "
            "compilation sleeve."
        ),
        interactions=(
            "Albums view: small cover: a main cover smaller than it is not copied; Find a "
            "better cover… is offered instead. Mixed covers: compilation albums decides "
            "whether compilations are planned at all. A track whose current cover is a "
            "reviewed cover, one a reviewer kept, one still waiting to be written or a "
            "stand-in is offered unchecked."
        ),
        when_to_change=(
            "Choose The picture of the album's main folder when your album folders are the "
            "reference and loose copies elsewhere often carry other pictures."
        ),
        safety=(
            "It only decides which picture is proposed. Nothing is written until you look at "
            "the cover in the write confirmation and press its button; each write is the "
            "artwork transaction's, with a verified backup, the journal and Undo."
        ),
    ),
    "mixed_covers_compilations": SettingDetails(
        decides=(
            "When included, a Various Artists album like Summer Hits is flagged, and Use the "
            "album's main cover would give the four tracks carrying their original singles' "
            "covers the compilation's sleeve after you confirm. A compilation is an album whose "
            "album artist is Various Artists (in any of its spellings); the fix's preview also "
            "reads each track's compilation flag and leaves out an album most of whose tracks "
            "carry it. By default, per-track original covers inside a compilation album are fine."
        ),
        options=(
            choice(
                "leave",
                "Leave them alone · Recommended",
                "Compilation albums are neither flagged Mixed covers (the filter, its count and "
                "the badge) nor offered the fix; the details panel says their tracks carry more "
                "than one picture and why that is fine.",
            ),
            choice(
                "include",
                "Include them",
                "Compilation albums are flagged and planned like any album: their tracks would "
                "all get the compilation's main cover after you confirm.",
            ),
        ),
        default=(
            "Leave them alone: a compilation's tracks may each keep "
            "their own original album's cover."
        ),
        example=(
            "Summer Hits (album artist Various Artists) has twelve tracks, eight carrying the "
            "compilation's sleeve and four their original singles' covers. Left alone, it is "
            "not Mixed covers; included, it is, and the fix would offer the four tracks."
        ),
        interactions=(
            "Mixed covers: main cover decides the main cover of the albums that are planned. "
            "the Albums list and the cover facts summary count Mixed covers by the same rule."
        ),
        when_to_change=(
            "Include them when you want every album, compilations too, to show one cover in "
            "Plex and players."
        ),
        safety=(
            "It only changes which albums are flagged and planned; nothing is written without "
            "the write confirmation."
        ),
    ),
    "mixed_covers_ties": SettingDetails(
        decides=(
            "What Use the album's main cover does with a Mixed covers album whose most common "
            "pictures are carried by the same number of tracks, so it has no clear main "
            "cover. Stand-ins never count, so a tie with a stand-in's picture is no tie. Two, "
            "three or more pictures can tie. the mixed album covers plan reports such an "
            "album as `needs_choice` with its tied candidates, and preview takes a `choices` "
            "entry for it."
        ),
        options=(
            choice(
                "ask",
                "Let me pick in the pre-review · Recommended",
                "The tied album is offered: the write confirmation shows its tied pictures side by "
                "side, large, each with its size, how many tracks carry it and from which folders, "
                "with nothing preselected. The picture you pick is written to the tracks that do "
                "not carry it; an album you leave unpicked is skipped.",
            ),
            choice(
                "leave",
                "Leave tied albums alone",
                "A tied album is left out of the fix; Choose a cover… still lets you "
                "write one by hand.",
            ),
        ),
        default=(
            "Let me pick in the pre-review: there is never an "
            "automatic tie-break, because a tie says the files disagree and only you can tell "
            "which picture is right."
        ),
        example=(
            "Northern Line has four tracks: two carry the album's sleeve and two a compilation's. "
            "With Let me pick, both pictures appear side by side; picking the sleeve writes it to "
            "the two compilation tracks. With Leave, the album is listed as a tie and nothing is "
            "offered."
        ),
        interactions=(
            "Mixed covers: main cover decides when there is a tie: most tracks overall, or "
            "within the folder that holds most of the album (two such folders with different "
            "pictures tie too). A tied picture under Albums view: small cover is shown but "
            "cannot be picked."
        ),
        when_to_change=(
            "Choose Leave tied albums alone to work through the clear albums first and come back "
            "to the ties later."
        ),
        safety=(
            "Nothing is written until you pick a picture and press the write button; each write "
            "is the artwork transaction's, with a verified backup, the journal and Undo."
        ),
    ),
}
