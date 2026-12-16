"""Explanations of Settings > Library (Full Auto): reviewed covers and three evidence holds.

The cover rows set the preferred size of a reviewed cover, what happens to a smaller one, and how
Discogs thumbnail and signed-URL pins are resolved. The hold rows decide whether Full Auto writes
an album when the fingerprint names another recording, when the header duration disagrees with the
decoded audio, and when a title is a placeholder.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "reviewed_cover_min_pixels": SettingDetails(
        decides=(
            "At the default 300 px, a 150-pixel Discogs thumbnail is replaced by a larger image a "
            "discovery offered, while a 224-pixel label scan with nothing larger on offer is "
            "embedded and marked for an upgrade. A reviewed cover is one a reviewer chose: Full "
            "Auto's `artwork_choices` (on a written track and on a held track's cover-only write), "
            "a pending cover retry (the confirmed cover retry) and the cover-only write. The image "
            "is measured after it is fetched and decoded, and after the writer took the largest "
            "rendition of the same image the provider serves (a Cover Art Archive 250, 500 or 1200 "
            "rendition becomes the original, an Apple 600 rendition the 3,000 px one, a Deezer 500 "
            "cover the 1,000 px one, when it is the same picture by its perceptual hash). What "
            "happens to a cover still under it is Reviewed covers: below the preferred size. Full "
            "Auto's preview reports it for each pin it fetches (`reviewed_cover_store` items); the "
            "cover search names it (`below_preferred_size`). A cover Full Auto ranks itself, and "
            "an the cover write a reviewer previews and confirms by hand, are not measured."
        ),
        options=(
            level(
                "0 (No minimum)",
                "Any decodable image is embedded, a 150-pixel thumbnail too; nothing is marked "
                "as under the preferred size.",
            ),
            level(
                "1-3,000 px",
                "A reviewed image smaller than this on its short side is under the preferred "
                "size: embedded when nothing larger was offered, or refused, as Reviewed "
                "covers: below the preferred size says.",
            ),
        ),
        default=(
            "300 px: covers chosen with care are at least 300 pixels on their short side, "
            "while a thumbnail pinned by mistake (Discogs' `uri150` image, 150 x 150 at JPEG "
            "quality 40) looks blurred, because Plex and players scale a cover up. It is a "
            "preference, not a hard floor: Reviewed covers: below the preferred size decides "
            "what happens to a smaller cover."
        ),
        example=(
            "A 1949 78-rpm single whose only image anywhere is a Discogs label scan of 224 x "
            "224 pixels: under the 300 px preference, no larger rendition and no other front "
            "were offered, so it is embedded (`cover_below_preferred_size`) and marked in the "
            "journal for a later upgrade; a 150 px Discogs thumbnail of a release whose 600 px "
            "image a discovery offered is replaced by that image instead."
        ),
        interactions=(
            "Discogs full size (Reviewed covers: Discogs full size) replaces a Discogs "
            "thumbnail by its full image first, when a discovery offered it. the cover search "
            "names each candidate's full-size `pin_target` and whether its preview is only a "
            "thumbnail (`preview_is_thumbnail`). Artwork's maximum dimension (Maximum "
            "dimension (px)) still scales a large cover down. Representative covers use the "
            "same preference: within each kind a larger candidate ranks first."
        ),
        when_to_change=(
            "Lower it (or set 0) for a library of small reviewed images you accept, such as "
            "photos of a bootleg's ticket; raise it when your reviewed covers come from "
            "high-resolution sources."
        ),
        safety=(
            "Only reviewed covers are measured, and a refused one is never written: the file "
            "keeps its cover. Every other artwork check (the allowed image hosts, the reviewed "
            "SHA-256, the backup, the verification, the journal and Undo) applies at every value."
        ),
    ),
    "reviewed_cover_below_minimum": SettingDetails(
        decides=(
            "What happens to a reviewed cover under Reviewed covers: preferred minimum size "
            "once the writer took the largest rendition of the same image a provider serves. "
            "The policy: a smaller cover is better than no cover when there is no other "
            "option; otherwise higher resolution is always preferred. Read by Full Auto's "
            "`artwork_choices`, a held track's reviewed cover, a cover retry and the "
            "cover-only write (and by Full Auto's preview prefetch). As far as the tool can "
            "tell, another option exists when a discovery of the file this process remembers "
            "offered another acceptable front (not another act's album, not a store graphic, "
            "not a representative image) at least the minimum on its short side; for a "
            "representative cover, another candidate of its kind that large. A pin with "
            "`allow_small: true` says the reviewer checked."
        ),
        options=(
            choice(
                "allow_when_no_larger",
                "Allow it when nothing larger exists · Recommended",
                "Embedded when no larger acceptable front was offered, or the pin says "
                "`allow_small: true`; the write reports `cover_below_preferred_size` (its "
                "width, height and the minimum; informational, no attention) and the journal "
                "marks the cover so the original cover check looks for a larger original "
                "later. When a larger front was offered it is refused "
                "(`reviewed_cover_too_small`) and the refusal names the larger covers to pin.",
            ),
            choice(
                "refuse",
                "Refuse it",
                "Refused (`reviewed_cover_too_small`, attention, no cover retry); the file "
                "keeps its cover.",
            ),
            choice(
                "always_allow",
                "Always allow it",
                "Embedded whatever else was offered; reported and marked as under the preferred "
                "size.",
            ),
        ),
        default=(
            "Allow it when nothing larger exists: a small cover is better than none, so the only "
            "acceptable cover is never refused just for its size, while a larger one that was "
            "offered still wins."
        ),
        example=(
            "A 1949 78-rpm label scan that only exists at 224 x 224 pixels on Discogs is "
            "embedded and marked; if Deezer had offered a 1,000 px front of the same single, the "
            "224 px pin would be refused with that Deezer cover named (pin it, or pin the scan "
            "with `allow_small: true`)."
        ),
        interactions=(
            "Reviewed covers: preferred minimum size sets the size; 0 turns the rule off. the "
            "list of upgraded covers lists the marked covers."
        ),
        when_to_change=(
            "Choose Refuse it to make the preferred size a hard floor; Always allow it when you "
            "check every pinned cover's size yourself."
        ),
        safety=(
            "A refused cover is never written and the file keeps its cover; an allowed one goes "
            "through every artwork check, the backup, the verification, the journal and Undo."
        ),
    ),
    "reviewed_cover_discogs_full_size": SettingDetails(
        decides=(
            "What happens to a reviewed cover named by a Discogs thumbnail URL "
            "(`i.discogs.com` at most 150 pixels a side, the API's `uri150`). Discogs serves "
            "each image at two signed addresses, `uri` (full size) and `uri150`; both show "
            "the same stored image (the encoded key after the image proxy's options). With "
            "this on, Full Auto, a held track's cover and the cover-only write look for a "
            "Discogs image of the same key that a discovery of this process offered (any "
            "track's, kept up to 12 hours) and embed that full image instead; the item's "
            "`artwork_choice_source` is `discogs_full_size`."
        ),
        options=(
            on(
                "The full image is used when a discovery offered it; the thumbnail's SHA-256 "
                "no longer binds (it names the thumbnail's bytes), the image is the same "
                "stored Discogs image. Without such a discovery the thumbnail is fetched and "
                "the minimum size refuses it."
            ),
            off(
                "The thumbnail is fetched as named and checked against its SHA-256; the "
                "minimum size (Reviewed covers: preferred minimum size) refuses it."
            ),
        ),
        default=(
            "On: the reviewer looked at the same picture, only smaller; its full "
            "image is the cover the reviewer meant."
        ),
        interactions=(
            "Reviewed covers: minimum size (Reviewed covers: preferred minimum size) measures "
            "whichever image is fetched. the cover search returns the full image as "
            "`pin_target`, so a pin made from it needs no replacement."
        ),
        when_to_change=(
            "Turn it off only to check what a thumbnail pin would do on its own (it is then "
            "refused under the default minimum)."
        ),
        safety=(
            "Only Discogs images of the same stored key are used, on Discogs' image host; every "
            "artwork check applies to the full image."
        ),
        example=(
            "You picked a small Discogs scan that an earlier search also found at full size. "
            "With this on, the write uses that larger image."
        ),
    ),
    "reviewed_cover_discogs_same_url": SettingDetails(
        decides=(
            "When the tool's download of a pinned Discogs URL has another SHA-256 than the "
            "reviewer's, the pin is refused or retried with up to five extra requests sent as a "
            "reviewer's client would. Discogs' image proxy answers one signed URL with other bytes "
            "by the request's Accept header (a plain download gets one JPEG, a request that "
            "accepts WebP other bytes of the same picture). With this on, the cover-only write, "
            "Full Auto's `artwork_choices` (and so a tranche job's cover pins), a held track's "
            "cover and the preview's reviewed-cover prefetch fetch the same URL again with the "
            "Accept headers a reviewer's client sends (none, `*/*`, `image/jpeg`, a browser's); "
            "when one of them returns exactly the reviewed bytes and the tool's download is the "
            "same picture (difference hashes at most 8 bits apart), the pin is accepted with "
            "`reviewed_cover_match` `discogs_same_url_variant`. The tool's own download is "
            "embedded."
        ),
        options=(
            on(
                "A Discogs pin of the same signed URL is checked as its reviewer downloaded it; "
                "at most five extra uncached requests, only after the SHA-256 and its uncached "
                "refetch failed. A SHA-256 none of them reproduces, or another picture, is "
                "refused."
            ),
            off(
                'Such a pin is refused ("does not match the reviewed artwork SHA-256") unless '
                "the pin carries the viewed image's `perceptual_hash`."
            ),
        ),
        default=(
            "On: because the proxy's bytes depend on the Accept header, a reviewer's Discogs "
            "pins can all fail the SHA-256 check while every Cover Art Archive, Deezer and Apple "
            "pin of the same review works; asking again as a reviewer's client does proves the "
            "reviewed bytes without a perceptual hash in every pin."
        ),
        example=(
            'Roy Orbison "Pretty Paper": the reviewer pinned the Discogs '
            "image of the 1963 Monument single 45-531 (`https://i.discogs.com/<signature>/"
            "rs:fit/g:sm/q:90/h:600/w:600/...`) with the SHA-256 of the JPEG a plain download "
            "returned; the tool's request accepts WebP and got other bytes. The same URL "
            "fetched without an Accept header returns the reviewed JPEG byte for byte, the "
            "tool's image is the same picture, and the cover is embedded."
        ),
        interactions=(
            "A pin with `perceptual_hash` (the cover search's pin_target always carries one, "
            "with `perceptual_hash_of`) is accepted within the same tolerance without extra "
            "requests. Discogs full size (Reviewed covers: Discogs full size) replaces a "
            "thumbnail pin first; its URL is another, so this check does not apply to it. The "
            "reviewed-cover store (Reviewed covers: keep the bytes) keeps the accepted bytes "
            "for the pin."
        ),
        when_to_change=(
            "Turn it off to require that every Discogs pin's SHA-256 is the tool's own "
            "download, or that it carries the viewed image's perceptual hash."
        ),
        safety=(
            "Only the same signed Discogs URL is asked again, and only its exact reviewed bytes "
            "prove what the reviewer saw; the tool's image must be the same picture. Every other "
            "artwork check (the allowed image hosts, the minimum size, the backup, the "
            "verification, the journal and Undo) applies."
        ),
    ),
    "full_auto_fingerprint_disagrees_release": SettingDetails(
        decides=(
            "Whether Full Auto takes its catalog route (an album an independent catalog "
            "names and whose original tracklist lists the song, without MusicBrainz release "
            "proof; its album and date are written) for a proposal research marked as not a "
            "recording the file's fingerprint names (\"proposal is not a recording the "
            'fingerprint names"). Such a proposal is another recording of the song (a '
            "re-recording, a remix, another performance), so the catalog's album is that "
            "recording's. A proposal whose identity research took from an edit's own recording "
            "(a radio or single edit of the album track, which takes the album) is not "
            "affected. The full and album routes, which have MusicBrainz release proof, are "
            "held too: the release proves the proposed recording's album, not the file's. Read "
            "for a new approval and for a saved automatic approval "
            "Full Auto replays; an approval that keeps the album (the identity route) is not "
            "affected."
        ),
        options=(
            choice(
                "review",
                "Leave the album for Review",
                "The catalog route is not taken: the track takes the identity route (its "
                "album, album artist and date kept; confident title and artist corrections "
                "written) or is held for Review. A full or album route approval is held "
                "(`fingerprint_disagrees_release`, Manual Release Review).",
            ),
            choice(
                "allow",
                "Write the catalog's album",
                "The catalog route writes the catalog's album and date, and the full and album "
                "routes write their release's album, as for any other proposal.",
            ),
        ),
        default=(
            "Leave the album for Review: a proposal for another recording of the song carries "
            "that recording's album, not the file's, while the identity route still writes the "
            "confident title and artist corrections. For example, the catalog route would "
            'write Guy Lombardo\'s "Auld Lang Syne" under an undated 1993 album of another of his '
            'recordings, The Four Seasons\' "December, 1963" under a recording not on "Who '
            "Loves You\", and 1958 singles under The Olympics' 1966 LP or The Impressions' 1981 "
            'album; the full route would write The Osborne Brothers\' 1967 "Rocky Top" under '
            '"From Rocky Top to Muddy Bottom" (1977), a collection of re-recordings, while the '
            "fingerprint names the 1967 recording."
        ),
        interactions=(
            "Moderate evidence decides whether the identity route writes the confident "
            "fields. A reviewer's decision that locks the album is not affected."
        ),
        when_to_change=(
            "Choose Write the catalog's album only if you accept a catalog's album for "
            "recordings the fingerprint does not confirm."
        ),
        safety=(
            "A reviewer's approval is written as it stands, and every write keeps its preview, "
            "backup, journal and Undo."
        ),
        example=(
            "A catalog names an album with the right title, but the audio fingerprint matches a "
            "different recording. The default leaves that album in Review."
        ),
    ),
    "full_auto_unreliable_header_duration": SettingDetails(
        decides=(
            "If an MP3's Xing or first-frame header misses its decoded length by over 15 % and 10 "
            "seconds, an automatic approval's album and date are held for Review, or the decoded "
            "length is trusted. Research compares the decoded length with the proposal's "
            "recording, but players and Plex show the header's length, so the file needs a look. "
            "Read for every automatic approval that writes the album (the full, album and catalog "
            "routes, a refreshed or replayed automatic approval); the identity route, which keeps "
            "the album, is not affected."
        ),
        options=(
            choice(
                "review",
                "Leave the album for Review",
                "The approval is held (`header_duration_unreliable`, with the header and "
                "decoded lengths); nothing is written.",
            ),
            choice(
                "decoded",
                "Trust the decoded length",
                "Research's comparison of the decoded length decides.",
            ),
        ),
        default=(
            "Leave the album for Review: players and Plex show the header's length, so the "
            "mismatch should be seen before the album is written. For example, a copy of Lil' "
            'Romeo\'s "My Baby" reads 5:33 from its header and 3:42 from its audio, and the full '
            'route would write his album "Lil\' Romeo" without anyone seeing the mismatch.'
        ),
        interactions=(
            "An MP3 whose header gives only an estimate (a variable bitrate without a "
            "Xing/Info/VBRI frame count, a bogus first frame) has its frames counted when it "
            "is inspected: the inventory's length is the counted one, the estimate is kept "
            "beside it (`header_duration_seconds`), research compares the counted length, and "
            "the file is not held here. The integrity audit reports the header problem "
            "separately; a repaired file is researched again."
        ),
        when_to_change=(
            "Choose Trust the decoded length when the header problems of your library are known "
            "and the decoded comparison is enough."
        ),
        safety="A reviewer's approval is written as it stands; the file is never repaired here.",
        example=(
            "A file header says 3 minutes and decoding finds 4 minutes. Leave the album for "
            "Review keeps that album decision out of an automatic write."
        ),
    ),
    "full_auto_placeholder_title": SettingDetails(
        decides=(
            "Whether Full Auto approves a proposal when the file's title or the proposal's title "
            'is a placeholder ("Track01", "Track 10", "Untitled", "Piste 3") and the '
            "fingerprint does not name the proposed recording. A placeholder names no song, so "
            "a title match is no evidence. Read for every automatic approval, the identity route "
            "too."
        ),
        options=(
            choice(
                "review",
                "Leave it for Review",
                "The approval is held (`placeholder_title`); nothing is written.",
            ),
            choice(
                "allow",
                "Allow the match",
                "The other checks decide.",
            ),
        ),
        default=(
            "Leave it for Review: placeholder titles match each other across unrelated albums; "
            'for example, "Track01" to "Track06" of a Pickin\' On Shania Twain album match '
            'other acts\' "TrackNN" tracks at recording confidence 0.7-0.95.'
        ),
        interactions=(
            "A proposal the fingerprint names (the AcoustID recording lead) is not affected."
        ),
        when_to_change=(
            "Choose Allow the match only for a library whose placeholders are real titles."
        ),
        safety="A reviewer's approval is written as it stands.",
        example=(
            "A newly scanned file is titled Track01 and the fingerprint fails to identify it. "
            "Full Auto leaves the title decision in Review."
        ),
    ),
}
