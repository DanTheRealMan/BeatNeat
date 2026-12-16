"""Explanations of Settings > Artwork: representative covers.

A track whose release has no cover anywhere can still get an image that represents its song
title, album or artist. ``artwork.discover_representative`` (``application/
representative_artwork.py``) finds such images; these settings choose the kinds and their order,
the generated text cover, the Wikimedia licences and whether Full Auto may use one by itself.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_NEVER_ORIGINAL = (
    "A representative cover is never claimed as the release's original front: discovery marks "
    "every candidate `representative: true`, the write's journal records the mark "
    "(`cover_marker`), and the original cover check looks for an original later. Every "
    "artwork check applies to it as to any cover: the allowed image hosts, the decoded-image "
    "validation, the reviewed SHA-256 or perceptual hash, the backup, the verification, the "
    "journal and Undo."
)

DETAILS: dict[str, SettingDetails] = {
    "representative_cover_kinds": SettingDetails(
        decides=(
            "Which kinds of representative cover Find a Representative Image searches for a "
            "track whose release has no original cover anywhere, and in which order it ranks "
            "them (nearest first). The kinds: the act's own album (`artist_album`: the act's "
            "album closest in time to the track's date, an album that carries the song first; "
            "Deezer's artist albums and track search, MusicBrainz's album and EP release "
            "groups with their Cover Art Archive fronts), a picture of the act "
            "(`artist_photo`: the image of the Wikidata item MusicBrainz links, a "
            "free-licensed Wikimedia Commons file; Deezer's artist picture; the Discogs "
            "artist page's images with the stored token) and an image of what the words name "
            "(`keyword_image`: free-licensed Commons images of the themes, places and other "
            "words of the title, album and artist, noise such as Disc 1 or Track 01 left "
            "out). The desktop's Find a Representative Image (Write a cover) and every "
            "interface read it; Full Auto reads it only with Representative covers in Full "
            "Auto set to Automatically when no original exists."
        ),
        options=(
            level(
                "A checked kind",
                "Searched, in the order of the list (Move Up and Move Down; changing Settings "
                'takes the list in order, for example `["artist_album", "keyword_image"]`).',
            ),
            level(
                "An unchecked kind",
                "Not searched: its providers are not asked. With every kind unchecked only the "
                "generated text cover is offered (when it is on).",
            ),
        ),
        default=(
            "All three, nearest first: the act's own album, a picture of the act, an image of "
            "the words. The order goes from the image closest to the release (another album "
            "of the same act) to the most general one. Within each kind a candidate at least "
            "Reviewed covers: preferred minimum size on its short side ranks before a smaller "
            "one, and a smaller one is still offered when nothing larger is."
        ),
        example=(
            'A self-released CD, "Wherever I Go" by a local singer, has no cover anywhere: '
            "Deezer lists no album of the singer, so `artist_album` offers nothing, "
            "`artist_photo` offers the singer's Deezer picture if there is one, `keyword_image` "
            "searches Commons for the album's and the title's words (a song \"Reach the World\": "
            'planet Earth), and the generated text cover "Wherever I Go · <artist>" comes last. '
            '"Wedding March, Processional" finds a wedding and a pipe organ; "Easter Party '
            'Music" Easter eggs; "San Antonio Rose" a red rose and San Antonio.'
        ),
        interactions=(
            "Generated text cover (Representative covers: generated text cover) adds the last "
            "kind. Wikimedia licences (Representative covers: Wikimedia licences) filters the "
            "Commons images of `artist_photo` and `keyword_image`. Each provider keeps its "
            "own rate limit (Deezer at most 2 requests a second, MusicBrainz, Discogs, "
            "Wikidata and Commons 1) and its cache; online lookups (Network privacy) off "
            "leaves only the generated cover."
        ),
        when_to_change=(
            "Put `keyword_image` first for libraries of themed albums (holidays, weddings, kids' "
            "songs) where an image of the subject suits better than another album's cover; "
            "uncheck `artist_photo` if you do not want photos of people as covers."
        ),
        safety="Discovery writes nothing. " + _NEVER_ORIGINAL,
    ),
    "artwork_show_posters_enabled": SettingDetails(
        decides=(
            "Whether Find a Representative Image checks Wikimedia Commons for a live show's "
            "poster. A candidate needs the same act, venue and full show date and a compatible "
            "licence. The search sends the act, venue and show year. A matched poster comes first, "
            "with its licence and source. The act's nearest available album cover follows it, "
            "then the other enabled kinds of representative cover."
        ),
        options=(
            on("Check for the exact show's poster, then offer the nearest album cover."),
            off("Keep the usual representative cover search."),
        ),
        default="Off. Enable it to include posters when you search for an image.",
        example=(
            "For Example Band at Example Hall on 29 February 2004, a licensed poster naming "
            "all three facts appears before the act's cover from the nearest album year."
        ),
        interactions=(
            "Online lookups must be enabled for Commons. The Wikimedia licence setting applies. "
            "You can still choose your own image file or HTTPS address in Review."
        ),
        when_to_change="Turn it on when you want to review posters for live recordings.",
        safety=(
            "Show posters use manual Cover review and a separate, exact preview. The artwork "
            "write uses the viewed bytes with confirmation, backup, verification and Undo. "
            "The confirmation shows the licence, source and attribution for sharing."
        ),
    ),
    "representative_cover_generated": SettingDetails(
        decides=(
            "When on, a 1,000 x 1,000 PNG of the album or title with the artist and year follows "
            "every searched image, picked unreviewed only when Full Auto embeds representatives "
            "automatically and nothing else turned up. The cover shows the album, or else the "
            "title, in large clean type, a rule, and the artist and year below, on a quiet "
            "background that the text picks from a fixed palette. It is drawn by BeatNeat "
            "itself (Pillow), so it exists for every track; it is marked generated and "
            "representative (`generated_text_cover`). Its address, `mp3gen:text-cover/v1/...`, is "
            "its own description: the same text draws the same image again at the write, from a "
            "pin, the journal or the reviewed-cover store."
        ),
        options=(
            on(
                "Offered as the last candidate of every representative discovery, after every "
                "searched kind."
            ),
            off("Not offered; only searched images are."),
        ),
        default=(
            "On, last: a text cover is an optional last resort, offered only after every "
            "searched image. A generated cover is never chosen by itself unless Representative "
            "covers in Full Auto is Automatically when no original exists and nothing else was "
            "found."
        ),
        example=(
            'A self-released church-retreat CD, "Retreat Musical Selections" (2009) by the '
            'Parish Choir: the generated cover reads "Retreat Musical Selections", a rule, '
            '"Parish Choir · 2009".'
        ),
        interactions=(
            "The other kinds come first (Representative covers: kinds). A Pillow upgrade that "
            "draws the text a few pixels differently still matches a pin by its perceptual "
            "hash."
        ),
        when_to_change="Turn it off if you prefer no cover to a text cover.",
        safety="Nothing is downloaded or written to draw it. " + _NEVER_ORIGINAL,
    ),
    "representative_cover_license": SettingDetails(
        decides=(
            'By default a CC BY-SA 4.0 photo of Easter eggs for "Easter Party Music" is offered '
            "with its author and licence, while the stricter choices leave out share-alike images "
            "or any image with a condition. Commons states each file's licence "
            "(`LicenseShortName`, `License`, `AttributionRequired`, `Restrictions`); BeatNeat "
            "sorts it into public domain, CC0, attribution (CC BY and the like), share-alike (CC "
            "BY-SA, GFDL, Free Art) or unknown, and every candidate names its licence, its author "
            "and a credit line (`attribution`). An unknown or non-free licence is never offered. "
            "Deezer's and Discogs' images carry no stated licence; this setting does not apply to "
            "them."
        ),
        options=(
            choice(
                "free",
                "Every free licence · Recommended",
                "Public domain, CC0, attribution and share-alike licences.",
            ),
            choice(
                "free_no_share_alike",
                "Free, without share-alike",
                "Public domain, CC0 and attribution licences; CC BY-SA and GFDL images are left "
                "out.",
            ),
            choice(
                "public_domain",
                "Public domain and CC0 only",
                "Only images without any condition.",
            ),
        ),
        default=(
            "Every free licence: only free licences are ever offered, and every free one is "
            "acceptable for a cover embedded in your own files, which is private use; keep the "
            "attribution with the file when you share it."
        ),
        example=(
            'For "Easter Party Music" a CC BY-SA 4.0 photo of Easter eggs is offered with '
            "its author and licence under Every free licence, left out under the other two."
        ),
        interactions=("Representative covers: kinds decides whether Commons is asked at all."),
        when_to_change=(
            "Choose Public domain and CC0 only if you plan to publish the files or their covers."
        ),
        safety=(
            "Only Commons images (upload.wikimedia.org and thumb.wikimedia.org under "
            "/wikipedia/commons/) are fetched; local Wikipedia uploads (which may be non-free) "
            "never are. " + _NEVER_ORIGINAL
        ),
    ),
    "full_auto_representative_covers": SettingDetails(
        decides=(
            'Under the default a reviewer\'s pinned Commons photo for "Wedding March" is embedded '
            "and marked in the journal, Never refuses even a pin, and the automatic choice embeds "
            "one unreviewed when no original exists. Representative candidates are only ever "
            "embedded through an explicit reviewed pin (Full Auto's `artwork_choices`, a held "
            "track's reviewed cover, a cover retry, a tranche cover pin, the cover-only write) "
            "unless this setting allows Full Auto to pick one itself. Read by Full Auto at its "
            "cover step (bound into its preview when not the default)."
        ),
        options=(
            choice(
                "pins_only",
                "Only a reviewer's pin · Recommended",
                "Full Auto never picks a representative cover by itself; a reviewer's pin of one "
                "(by its `provider_key` and `image_id`, or its `image_url` and `sha256` with "
                "`representative_kind`) is embedded like any reviewed cover, after the same "
                "checks, and marked in the journal.",
            ),
            choice(
                "never",
                "Never in Full Auto",
                "Full Auto embeds no representative cover, not even a pinned one: the item "
                "says so (`provider_not_allowed`); write it with Write a cover (the "
                "cover-only write).",
            ),
            choice(
                "automatic_when_none",
                "Automatically when no original exists",
                "When Full Auto writes a track and its artwork discovery offered no original "
                "cover, it embeds the first candidate of Find a Representative Image (in the "
                "order of Representative covers: kinds, the generated cover last) without a "
                "review; the item reports `artwork_representative_automatic`. This goes "
                "against pre-reviewing every cover.",
            ),
        ),
        default=(
            "Only a reviewer's pin: every cover is pre-reviewed, so Full Auto never chooses a "
            "representative cover on its own unless a setting explicitly allows it."
        ),
        example=(
            'A pinned Commons photo of a pipe organ for "Wedding March" is embedded by Full '
            "Auto under Only a reviewer's pin; the same track without a pin keeps its current "
            "cover (no original was found) unless Automatically when no original exists is "
            "chosen."
        ),
        interactions=(
            "A held track's reviewed cover (Held tracks' covers) and cover retries follow it "
            "too. A representative cover is written as its own artwork transaction (never "
            "inside the metadata rewrite), so its journal carries the mark."
        ),
        when_to_change=(
            "Choose Never in Full Auto to keep Full Auto to original covers; choose "
            "Automatically when no original exists only for a library you will not review."
        ),
        safety=_NEVER_ORIGINAL,
    ),
}
