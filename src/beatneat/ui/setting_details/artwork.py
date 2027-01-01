"""Explanations of Settings > Artwork.

The cover sources of artwork discovery (the album group, the folder, Plex, Discogs and the keyed
sources), the Discogs single search, the edition and country ranking, Full Auto's handling of
store graphics and reviewed covers, and how covers are embedded.
"""

from __future__ import annotations

from beatneat.providers.lastfm_top_tags import (
    LASTFM_API_TERMS_URL,
    LASTFM_ARTWORK_WARNING,
    LASTFM_PERSONAL_USE,
)
from beatneat.ui import messages_pages as pages
from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "artwork_allow_artist_images_without_licence": SettingDetails(
        decides=(
            "When on, the artist image gallery lets a photo with no stated licence, such as a "
            "Fanart.tv photo naming only a photographer, be previewed and saved to the artist "
            "folder, still labeled Licence not stated."
        ),
        options=(
            on("Save them like any other image. The gallery still labels them Licence not stated."),
            off("Show them for discovery only, with the source and any copyright information."),
        ),
        default="On. Photos without a stated licence can be saved like any other image.",
        interactions=(
            "Wikimedia Commons is enabled per search in the artist image gallery. "
            "Fanart.tv and TheAudioDB use their existing source settings. An image whose licence "
            "restricts saving is never saved, whatever this setting says."
        ),
        when_to_change="Turn this off to save only images with a stated reuse licence.",
        safety=(
            "Each save still requires an exact MusicBrainz identity, a preview and confirmation, "
            "and has an Undo. This setting stays on this computer."
        ),
        example=(
            "A Fanart.tv photo that lists only a photographer shows Licence not stated. With this "
            "on, you can preview and save it to the artist folder."
        ),
    ),
    "cover_write_skip_identical": SettingDetails(
        decides=(
            "When on, Write a cover compares bytes after any size cap or conversion and lists a "
            "matching track as Up to date, with no backup or write; off, the preview and "
            "confirmed write include it."
        ),
        options=(
            on("List an exact match as Up to date and leave the track untouched."),
            off("Include those tracks in the preview and confirmed write."),
        ),
        default="On. The tool skips a track when the cover bytes already match.",
        interactions="The comparison uses the cover after any size cap or image conversion.",
        when_to_change="Turn it off if you need a newly journaled cover write for a track.",
        safety="The preview lists the tracks it will write. Skipped tracks get no backup or write.",
        example=(
            "If three of ten selected tracks already contain the exact image, those three are "
            "shown as Up to date."
        ),
    ),
    "cover_write_keep_larger_existing": SettingDetails(
        decides="Whether Write a cover preserves an embedded cover with more pixels.",
        options=(
            on("Show both sizes and keep the larger embedded cover."),
            off("Allow the selected cover, whatever the current cover's size."),
        ),
        default=(
            "On. A 1,200 \u00d7 1,200 cover stays embedded when the preview proposes "
            "600 \u00d7 600."
        ),
        interactions="The comparison uses the size the new embedded cover will have after scaling.",
        when_to_change="Choose Replace anyway in one preview when a smaller cover is correct.",
        safety=(
            "Replace anyway makes a new preview. Writing still requires confirmation. "
            "Undo needs the saved backup."
        ),
        example=(
            "A track has a 2,000 by 2,000 cover and you select a 1,000 by 1,000 image. With "
            "this on, the larger cover stays."
        ),
    ),
    "artwork_preserve_capped_originals": SettingDetails(
        decides=(
            "Whether a smaller embedded cover needs a verified full-size original in the "
            "album folder."
        ),
        options=(
            on("Preview a new full-size Folder image or reuse an existing byte-identical copy."),
            off("The cover can be embedded at the configured dimension as usual."),
        ),
        default="Off. Downscaling uses the configured size without checking the album folder.",
        interactions=(
            "The maximum dimension determines when this rule checks for the original. Every "
            "folder included in the artwork preview needs its own matching folder image."
        ),
        when_to_change=(
            "Turn it on when you use small embedded covers and want to keep larger originals. "
            "For a 3,000 px scan and a 1,400 px limit, keep the original as Folder.jpg, "
            "Folder.jpeg or Folder.png."
        ),
        safety=(
            "Manual cover writes list any new file for explicit confirmation and keep Undo. "
            "A conflicting Folder image blocks creation. Full Auto requires an existing "
            "byte-identical original."
        ),
        example=(
            "If a 3,000 pixel cover is reduced to 1,000 pixels for embedding, the preview can "
            "include a full-size Folder image beside the tracks."
        ),
    ),
    "artwork_folder_image_format": SettingDetails(
        decides="Which format a new full-size Folder image uses when embedding is size-capped.",
        options=(
            choice(
                "original",
                "Keep the cover's format",
                "Keep the reviewed JPEG or PNG byte for byte as Folder.jpg or Folder.png.",
            ),
            choice(
                "jpeg",
                "Always JPEG",
                "Keep JPEG bytes or make a high-quality full-size Folder.jpg from another format.",
            ),
        ),
        default="Keep the cover's format keeps the full-size image's exact bytes.",
        interactions=(
            "This applies when the preview includes a full-size Folder image. The format of "
            "the embedded rendition follows the artwork writer's usual rules."
        ),
        when_to_change="Choose Always JPEG when equipment expects Folder.jpg.",
        safety=(
            "Preview binds the exact filename and bytes. An existing conflicting image blocks "
            "creation. Undo verifies the created image before removing it."
        ),
        example=(
            "When the reviewed original is a PNG, Keep the cover's format saves it as Folder.png."
        ),
    ),
    "folder_art_find_album_folders_outside_audit": SettingDetails(
        decides="Where Folder artwork looks for other copies of the selected album.",
        options=(
            on("Find verified same-album folders anywhere in the saved library."),
            off("Offer same-album folders already listed by this audit."),
        ),
        default="Off. Review image copies within the folders you audited.",
        interactions=(
            "Copy shared album images enables the option to copy newly prepared Folder, back "
            "and disc images. The destination must hold an exact match of the same album."
        ),
        when_to_change="Turn it on when an album's tracks are split across saved library folders.",
        safety=(
            "Every copy requires a checked destination and an exact preview. "
            "The transaction creates absent image files and gives them verified Undo."
        ),
        example=(
            "An alternate folder for the same album was outside your audit. With this on, "
            "Folder artwork can still offer that matching folder."
        ),
    ),
    "artwork_save_back_cover": SettingDetails(
        decides="Whether a manual cover write offers the selected release's back image.",
        options=(
            on("Preview the approved Cover Art Archive back image as back.jpg or back.png."),
            off("Leave album back images as they are and use the approved front cover."),
        ),
        default="Off. A cover write leaves the album's back images as they are.",
        interactions=(
            "Uses the exact Cover Art Archive release of the selected front cover. "
            "The folder must hold a verified single album."
        ),
        when_to_change=(
            "Turn it on to keep the artwork, liner notes or track list from the back cover "
            "beside the album tracks."
        ),
        safety=(
            "The preview names the exact file. An existing back image blocks creation across "
            "supported extensions. Undo can remove the reviewed image after verifying its bytes."
        ),
        example=(
            "You choose an album release with an approved rear scan. With this on, the preview "
            "can include back.jpg or back.png."
        ),
    ),
    "artwork_save_disc_images": SettingDetails(
        decides="Whether a manual cover write offers verified disc images for the album folder.",
        options=(
            on("Preview disc.jpg or disc.png. Multiple discs use disc1, disc2 and so on."),
            off("Leave the album's disc images as they are and use the approved front cover."),
        ),
        default="Off. Cover writes leave disc scans in the album folder as they are.",
        interactions=(
            "Uses the selected Cover Art Archive release. When the folder has tracks from "
            "several discs, image labels must identify the disc numbers recorded on the tracks."
        ),
        when_to_change=(
            "Turn it on to keep the release's disc label scans beside its audio files."
        ),
        safety=(
            "The preview shows every image path. Existing disc names block creation across "
            "supported extensions. Undo can remove each exact created image."
        ),
        example=(
            "For a two-disc album with verified disc scans, the preview can include disc1.jpg "
            "and disc2.jpg."
        ),
    ),
    "artwork_storefront_country": SettingDetails(
        decides=(
            "Which Apple storefront supplies candidate covers in a cover search. Enter an "
            "ISO two-letter country code to search that storefront and to look up an exact "
            "collection there. Deezer uses its existing search."
        ),
        options=(
            level(
                "Automatic",
                "Leave it blank to search the United States and use the current UK fallback.",
            ),
            level(
                "Country code",
                "A code such as JP sends the cover search to Apple's Japan storefront.",
            ),
        ),
        default="Automatic. The empty field keeps the usual Apple storefront fallback.",
        interactions=(
            "Cached Apple cover results for each explicit country are kept separately. A country "
            "applies to cover discovery and exact collection cover lookup. Recording and release "
            "research use their existing searches."
        ),
        when_to_change=(
            "For a collection released in Japan, enter JP before searching again. Clear the field "
            "to return to the usual selection of stores."
        ),
        safety=(
            "The setting changes only the country value sent with existing Apple cover requests. "
            "Cover writes still require the usual selection, preview and confirmation."
        ),
        example="Enter JP to search Apple's Japan storefront for a Japanese album edition.",
    ),
    "artwork_release_group_enabled": SettingDetails(
        decides=(
            "When on, a candidate whose own release has no archive scan, such as a reissue, gets "
            "its album's representative front, which counts toward the three covers and can be the "
            "recommended cover Full Auto embeds. It is asked only when the candidate names an "
            "album group; for a reviewer's album (a `manual-values` candidate) whose original "
            "editions show no clean front it is also the first fallback. Every discovery reads it: "
            "the desktop Review artwork panel, the cover search and the batch cover search, "
            "Process to Approval (Process To Approval) and Full Auto; desktop, CLI, HTTP API and "
            "MCP read the same saved settings, and the settings update saves them."
        ),
        options=(
            on(
                "The album group's representative front is requested (no credential; the Cover "
                "Art Archive's rate limit and cache) and offered with its provenance. It counts "
                "toward the three covers that decide whether the deeper edition search and the "
                "linked Discogs releases are asked, and as a Cover Art Archive cover it can be "
                "the recommended cover Full Auto embeds."
            ),
            off(
                "The album-group cover is not asked: one request less per discovery. The exact "
                "release's own archive images, its known editions and the deeper search of the "
                "group's other editions (when fewer than three covers were found) still run, "
                "and Fanart.tv, when enabled, still answers for the group."
            ),
        ),
        default=(
            "On: it needs no credential and answers only for the exact album group research "
            "matched, so a candidate whose own release has no archive scan (a reissue, a later "
            "edition) still gets the album's cover in the first wave."
        ),
        interactions=(
            "Applies only to a candidate with a MusicBrainz album group. Fanart.tv (Fanart.tv "
            "source) is the other album-group source of the same wave. The deeper search of "
            "the group's other editions and the album search ask MusicBrainz, so they run "
            "only while MusicBrainz is on. The request runs within Parallel source limit and "
            "the shared 55-second search budget. Not bound into the Full Auto preview: a "
            "change applies to the next discovery."
        ),
        when_to_change=(
            "Leave it on. Turn it off only to save one Cover Art Archive request per discovery, "
            "or when only the matched release's own scans should be offered."
        ),
        safety=(
            "An album-group cover is only a candidate: its preview passes the same validation "
            "as every cover (JPEG, PNG or WebP, decoded within 16,384 px a side and 40 MP), "
            "requests use HTTPS to the Cover Art Archive (and its archive.org redirects) only, "
            "and every embed needs the exact image preview, a verified backup and the write "
            "transaction. Undo needs the saved backup."
        ),
        example=(
            "When an exact edition has no front scan, the Cover Art Archive can still offer the "
            "representative front from its album group."
        ),
    ),
    "artwork_local_sources_enabled": SettingDetails(
        decides=(
            "Whether artwork discovery also offers covers the library already holds for the "
            "target album: the folder images cover, folder and front (JPEG or PNG) and album "
            "(.jpg, .png) in the track's own folder, only when that folder or its parent "
            "names the album (alone, or with the artist), and the embedded front covers of up "
            "to 32 tracks in the same folder whose album tag is the candidate's album and "
            "whose artists include its artist. It runs in the first wave without any network "
            "request, in every discovery: the desktop Review artwork panel, the cover search "
            "and the batch cover search, Process to Approval and Full Auto; every interface "
            "reads the same saved setting (changing Settings)."
        ),
        options=(
            on(
                "Matching folder and sibling covers are offered as candidates (at most six). A "
                "folder or sibling image that is the file's own embedded cover (the same bytes, "
                "or a difference hash within 8) is left out and the source outcome says so. "
                "Found images count toward the three covers that decide the deeper "
                "edition and linked Discogs searches, and any image found keeps the Brave "
                "fallback from running."
            ),
            off(
                "The folder and its tracks are not read for covers; discovery offers provider "
                "covers only. A reviewer's own image file (Choose Image File, `image_path`) is "
                "unaffected."
            ),
        ),
        default=(
            "On: it costs no network request, reads only the track's own folder, and lets a "
            "reviewer reuse the cover the album's other tracks already carry."
        ),
        interactions=(
            "Full Auto never embeds a folder or sibling cover, even one named in "
            "`artwork_choices` (the provider is not on its allow-list); embed it from Review. "
            "Plex source is the other contextual source. Because a found image counts as a "
            "cover, it can keep the deeper edition search, the linked Discogs releases "
            "(`few_covers`) and Brave Image Search (Brave Image Search source) from running. "
            "Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it off when folder images in your library are unreliable or when only "
            "provider covers should be offered; leave it on to reuse covers the album's other "
            "tracks already carry."
        ),
        safety=(
            "Discovery never reads outside the track's folder, skips links, reads at most 2,000 "
            "directory entries and never offers the file its own cover. Every embed still needs "
            "the exact image preview, a verified backup and the write transaction. "
            "Undo needs the saved backup."
        ),
        example=(
            "When the file is in a folder named Coastlines, a matching Folder.jpg there can "
            "appear among the candidates from the first search."
        ),
    ),
    "artwork_plex_source_enabled": SettingDetails(
        decides=(
            "When on, discovery offers the Plex album's poster unless it is the file's own "
            "embedded cover, and a found poster counts toward the three covers that decide the "
            "deeper searches. The source finds that album through the exact path-mapped Plex track "
            "of the same title and artist (Windows music root to Plex server root) and offers its "
            "poster only when the album has the candidate's album title, a trailing qualifier "
            "aside, and an album artist that is not another act. It runs in the first wave of "
            "every discovery: the desktop Review artwork panel, the cover search and the batch "
            "cover search, Process to Approval and Full Auto; every interface reads the same saved "
            "setting (changing Settings)."
        ),
        options=(
            on(
                "With Plex fully configured, the poster is offered as a candidate. A poster that "
                "is the file's own embedded cover (the same bytes, or a difference hash within "
                "8) is left out and the source outcome says so. A found poster counts toward the "
                "three covers that decide the deeper searches and keeps the Brave fallback from "
                "running."
            ),
            off(
                "Plex is not asked during discovery. Plex synchronization, including poster "
                "updates after a write, is unaffected."
            ),
        ),
        default=(
            "Off: Plex takes an album's poster from its files, so the poster repeats a cover the "
            "library already carries and never proves the identified original release. After "
            "an album change it can even be the previous album's cover still in the file: a "
            "Christmas song such as Perry Como's O Holy Night or Darlene Love's Christmas (Baby "
            "Please Come Home), retagged from a compilation to its original album, would get "
            "the compilation's cover back through the Plex poster. A poster that is the file's "
            "own cover is therefore always left out."
        ),
        interactions=(
            "Needs the Plex settings of Settings > Plex and media servers > Connection: Plex "
            "integration, Plex token, Music library, Windows music root and Plex server root; "
            "without one of them, or when no token is stored under its reference, the source "
            "is left out. Full Auto never embeds a Plex poster, even one named in "
            "`artwork_choices`; embed it from Review. Local source is the other contextual "
            "source. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it on when the Plex posters of your albums are trustworthy and you want them "
            "offered in Review; keep it off while Plex takes its posters from the files, where "
            "it can only repeat their (possibly wrong) covers."
        ),
        safety=(
            "The poster of another album or another act is never offered, nor the file's own "
            "cover; discovery only reads from the configured Plex server and changes nothing "
            "there. Every embed still needs the exact image preview, a verified backup and the "
            "write transaction. Undo needs the saved backup."
        ),
        example=(
            "A file and its matched Plex entry belong to the same album. With this on, the "
            "album's Plex poster can appear as a candidate."
        ),
    ),
    "artwork_include_linked_discogs": SettingDetails(
        decides=(
            "When on, each discovery makes up to three more rate-limited MusicBrainz and Discogs "
            "lookups even when three covers of the act were already found, offering a label scan "
            "for review but never recommending it. A pre-LP single without a picture sleeve often "
            "has only a label scan, and only on Discogs. It is the default of "
            "`include_linked_discogs` on the cover search and the batch cover search (a value "
            "passed on the call wins) and applies to every discovery, the desktop Review artwork "
            "panel's, Process to Approval's and Full Auto's included; every interface reads the "
            "same saved setting."
        ),
        options=(
            on(
                "Each discovery makes up to three more lookups (a MusicBrainz link request and a "
                "Discogs release request each, cached and rate-limited) and offers their images; "
                "the result reports `include_linked_discogs` true and `linked_discogs_reason` "
                "`requested`. A label scan is offered for review, never recommended, because it "
                "is not a front."
            ),
            off(
                "The linked releases are asked only when fewer than three covers of the act "
                "were found (`few_covers`), or for a single, an EP or a release before 1970 "
                "while Linked Discogs for singles is on; a call can still pass "
                "`include_linked_discogs: true`."
            ),
        ),
        default=(
            "Off: each discovery would make up to three more rate-limited MusicBrainz "
            "and Discogs requests. The option is meant for a pre-LP single such as Billy "
            "Bland's Let the Little Girl Dance (Discogs 8160036), whose store graphics meet the "
            "three-cover threshold, so its label scan is offered only when the linked release "
            "is asked. Linked Discogs for singles (on by default) already asks the linked "
            "releases of such singles."
        ),
        interactions=(
            "Linked Discogs for singles asks the same releases for singles, EPs and pre-1970 "
            "releases only; with this setting on it adds nothing. No Discogs setting is "
            "required: the lookup works without a token at Discogs' anonymous rate, and a "
            "stored Discogs token (Discogs catalog, Discogs catalog credential reference) "
            "authenticates it and raises the limit. Requests per second caps the rate. The "
            "link comes from MusicBrainz, so with MusicBrainz off no linked release is asked. "
            "Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it on for a run over obscure releases whose only images are on Discogs; keep "
            "it off for large album batches, where the extra requests slow every search."
        ),
        safety=(
            "Only Discogs releases an exact MusicBrainz release links are read (no keyword "
            "search), images come only from Discogs' image host over HTTPS, and the token is "
            "never logged. A label scan is never recommended, so Full Auto embeds one only when "
            "a reviewer chose it."
        ),
        example=(
            "If three other pictures already turned up, this option still checks the Discogs "
            "releases linked to the exact MusicBrainz edition."
        ),
    ),
    "artwork_linked_discogs_for_singles": SettingDetails(
        decides=(
            "With it on, a single, an EP or a pre-1970 release is offered the label scan or "
            "picture sleeve of up to three Discogs releases its MusicBrainz releases link, even "
            "beside three store covers. The kind comes from the candidate release's MusicBrainz "
            'primary type, else a store\'s "- Single" or "- EP" title or a release titled as '
            "the song; any release dated 1969 or earlier counts, and a reviewer's album that "
            "MusicBrainz knows as an Album group is never a single. Every discovery reads it (the "
            "desktop Review artwork panel, the cover search and the batch cover search, "
            "Process to Approval, Full Auto) on every interface."
        ),
        options=(
            on(
                "Such a release asks its linked Discogs releases on every search; the result "
                "says why in `linked_discogs_reason` (`single`, `ep` or `pre_1970`), and when "
                "this rule alone asked them the source outcome names it. A call that passes "
                "`include_linked_discogs: false` turns it off for that search (the linked "
                "releases are then asked only when fewer than three covers of the act were "
                "found)."
            ),
            off(
                "Only Linked Discogs releases, a call's `include_linked_discogs: true` or "
                "fewer than three covers of the act (`few_covers`) ask the linked releases."
            ),
        ),
        default=(
            "On: an early single that is held for its cover often has no front anywhere, only "
            "a label scan or only a modern store graphic, and without this rule its linked "
            "Discogs release is asked only in the few discoveries that found fewer than three "
            "covers."
        ),
        interactions=(
            "With Linked Discogs releases on, every release already asks them (reason "
            "`requested`). Discogs single releases adds the single's own 7-inch and 78 rpm "
            "releases found by search, and Cover editions ranks a pre-1970 single's store "
            "graphic below the release's own archive or Discogs image. No Discogs setting is "
            "required; a stored Discogs token (Discogs catalog credential reference) raises "
            "the rate limit. It needs MusicBrainz, which holds the links. Not bound into the "
            "Full Auto preview."
        ),
        when_to_change=(
            "Keep it on for libraries with 1950s and 1960s singles; turn it off only to keep "
            "Discogs requests to a minimum, for example on a slow connection."
        ),
        safety=(
            "Only releases an exact MusicBrainz release links are read. Their images are "
            "candidates ranked with every other cover, a label scan is never recommended, and "
            "every embed needs the exact image preview, a verified backup and the write "
            "transaction. Undo needs the saved backup."
        ),
        example=(
            "A 1962 single already has three store images. This option also asks its linked "
            "Discogs releases for the sleeve or label."
        ),
    ),
    "artwork_discogs_single_search": SettingDetails(
        decides=(
            "When on, discovery of a single or EP runs format-filtered searches by artist and song "
            "title for its 7-inch, 10-inch, 45 and 78 rpm (shellac) releases and offers up to six "
            "of their primary images, each a sleeve or the label. Kept are releases whose title "
            'names the song (the whole title or one side of "A / B"), formatted as such a single '
            "or EP and not an LP or album, never an unofficial release, ranked and filtered by the "
            "single search's settings (Discogs searches per single, EPs, reissues, undated "
            "releases, years after the original year, preferred pressing countries); another act's "
            "single of the song is left out. A release that is only dated before 1970 (an album) "
            "is not searched. Every discovery reads it (the desktop Review artwork panel, the "
            "cover search and the batch cover search, Process to Approval, Full Auto) on every "
            "interface."
        ),
        options=(
            on(
                "With the Discogs catalog and its token, the discovery of a single or an EP "
                "runs up to Discogs searches per single format-filtered Discogs searches, the "
                "78s and singles of the original year first (each cached 30 days, a negative "
                "answer 12 hours), and offers up to six images; the source outcome says the "
                "7-inch, 10-inch, 45 and 78 rpm releases were searched."
            ),
            off(
                "Discogs is searched only for album masters (a reviewer's album) and through "
                "the linked releases."
            ),
        ),
        default=(
            "On: many singles held for their cover have no front anywhere in the other "
            "sources, and the album-master search skips singles, so without this search a "
            "single's own release is found only when a MusicBrainz release links it."
        ),
        interactions=(
            "Needs Discogs catalog and its token (Discogs catalog credential reference) on "
            "Settings > Identification and research; without them the setting has no effect. "
            "The search shares Discogs' limit of one request per second, capped by Requests "
            "per second. Linked Discogs for singles asks the linked releases of the same "
            "singles. Discogs searches per single, EPs, Reissues and Undated releases in the "
            "single search, Years after the original year and Preferred pressing countries "
            "(`artwork_discogs_single_*`) decide which releases it offers. Not bound into the "
            "Full Auto preview."
        ),
        when_to_change=(
            "Keep it on for libraries with many 45s and 78s; turn it off to save the Discogs "
            "search per single or EP discovery."
        ),
        safety=(
            "Images come only from Discogs' image host over HTTPS with the stored token, never "
            "logged; another act's single is never offered, and a found image is a candidate "
            "like any other: every embed needs the exact image preview, a verified backup and "
            "the write transaction. Undo needs the saved backup."
        ),
        example=(
            "For Alder's original single Low Tide, the search can offer a Discogs scan of the "
            "7-inch pressing."
        ),
    ),
    "artwork_discogs_single_requests": SettingDetails(
        decides=(
            "At one request per second, the default three costs an uncached single at most three "
            "seconds; a limit of one is fastest but misses a song Discogs files without the first "
            "query's format. The limit covers the Discogs single releases search for the song's "
            "own 7-inch, 10-inch, 45 and 78 rpm releases. The searches run in this order and stop "
            "as soon as one finds an original single (dated, no reissue, within the year window): "
            "the 78s (`format=Shellac`) of the original year for a single up to 1959, the singles "
            "(`format=Single`) of that year, the unfiltered relevance search, then the 78s of any "
            "year. A single after 1959 asks the singles of its year, then the unfiltered search; "
            "an EP its EPs of the year, then the unfiltered search. Every discovery reads it (the "
            "desktop Review artwork panel, the cover search, the batch cover search, Process to "
            "Approval, Full Auto) on every interface; the settings update saves it."
        ),
        options=(
            level(
                "1",
                "Only the first query: the 78s of the original year (a single up to 1959) or "
                "its singles (after 1959). Fastest; a song Discogs files without that format is "
                "not found.",
            ),
            level(
                "2-3",
                "Adds the singles of the year and the unfiltered search, which answers a small "
                "catalog whole (Les Paul and Mary Ford's 1951 78s and 45s).",
            ),
            level(
                "4-6",
                "Adds the 78s of any year (an original year MusicBrainz dates later). Each "
                "search is a request at one per second; cached searches cost nothing.",
            ),
        ),
        default=(
            "3: in Discogs' answers the first or second search usually finds the originals "
            "(Bill Haley's 1954 78s with one `format=Shellac&year=1954` search, the Kingsmen's "
            "1963 45s with one `format=Single&year=1963` search), and the third covers the small "
            "catalogs, so a single costs at most three seconds."
        ),
        interactions=(
            "Needs Discogs single releases, Discogs catalog and its token (Discogs catalog "
            "credential reference). Each search is cached on its own for the Cache retention "
            "(Cache retention, an empty answer 12 hours), so a larger budget later asks only "
            "the searches not cached yet. EPs in the single search, Reissues, Undated "
            "releases, Years after the original year and Preferred pressing countries decide "
            "what the searches offer. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Raise it when original 78s or 45s are missing from a library of 1950s singles; "
            "lower it to speed up large batches when the first search usually answers."
        ),
        safety=(
            "Only Discogs' search with the stored token over HTTPS, at most one request per "
            "second; found images are candidates like any other, and every embed needs the "
            "exact image preview, a verified backup and the write transaction. "
            "Undo needs the saved backup."
        ),
        example=(
            "For a 1958 single, a limit of one allows the first format-filtered search. More "
            "can include additional formats or years."
        ),
    ),
    "artwork_discogs_single_eps": SettingDetails(
        decides=(
            "Where an EP (a four-track 7-inch, a maxi-single or a mini-album) that carries "
            "the song ranks among the Discogs releases the single search offers for a single. "
            "An EP's own search (the release is an EP) always prefers EPs, whatever this "
            "value. Every discovery reads it, on every interface; the settings update saves "
            "it."
        ),
        options=(
            choice(
                "after_singles",
                "After the singles and 78s",
                "Singles and 78s of the song are offered first, its EPs after them.",
            ),
            choice(
                "with_singles",
                "With the singles",
                "EPs rank like singles, by year, country and title.",
            ),
            choice(
                "never",
                "Never for a single",
                "An EP is not offered for a single at all.",
            ),
        ),
        default=(
            "After the singles and 78s: for Elvis Presley's 1956 singles Discogs' search "
            "answers mostly with four-track EPs above the single, and an EP's sleeve is not the "
            "single's."
        ),
        interactions=(
            "Only the Discogs single search (Discogs single releases) is affected; the "
            "offered covers still pass the usual ranking, the another-act check and, for Full "
            "Auto, Store graphics of pre-1970 singles. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Choose With the singles for a library of EP-era releases whose EP sleeve you "
            "prefer; choose Never when EP sleeves keep winning over a single's label."
        ),
        safety=(
            "The order of the offers changes, nothing else: a cover is embedded only through "
            "the exact image preview, a verified backup and the write transaction. "
            "Undo needs the saved backup."
        ),
        example=(
            "With EPs after singles and 78s, an EP cover stays behind a qualifying original "
            "single sleeve for the same song."
        ),
    ),
    "artwork_discogs_single_offer_reissues": SettingDetails(
        decides=(
            "When on, a Discogs release marked Reissue, Repress or Remastered appears after every "
            "original pressing of the song; off, a later design such as a 1981 UK sleeve of a "
            "1950s single is left out. Without a known year a reissue is always offered, after "
            "the originals. Every discovery reads it, on every interface."
        ),
        options=(
            on("Reissues are offered after every original release of the song."),
            off(
                "Reissues are left out (a reissue's sleeve or label is a later design, such as "
                "a 1973 French or a 1981 UK reissue of a 1950s single)."
            ),
        ),
        default=(
            "Off: the single search looks for the original record's artwork, and a "
            "reissue is the wrong edition whenever the year is known."
        ),
        interactions=(
            "Works with Years after the original year, which leaves out later pressings "
            "whether or not they are marked. Unofficial releases (bootlegs, such as Thai EPs "
            "of Patti Page's songs) are never offered, whatever this value. Not bound into "
            "the Full Auto preview."
        ),
        when_to_change=(
            "Turn it on when a single's only Discogs images are reissues and you would rather "
            "review one than have none."
        ),
        safety=(
            "An offered reissue is a candidate like any other: a reviewer sees it, and every "
            "embed needs the exact image preview, a verified backup and the write transaction. "
            "Undo needs the saved backup."
        ),
        example=(
            "If the original 1961 pressing and an eligible 1962 repress both appear, this "
            "option allows the repress after the original."
        ),
    ),
    "artwork_discogs_single_offer_undated": SettingDetails(
        decides=(
            "Whether a Discogs release without a year may be offered for a single. Undated "
            "releases are offered only when no dated release of the song is left after the "
            "other rules, and then last. Every discovery reads it, on every interface."
        ),
        options=(
            on("An undated release is offered as a last resort, after every dated one."),
            off(
                "An undated release is never offered, so a single with only undated releases "
                "gets no cover from this search."
            ),
        ),
        default=(
            "On, as a last resort only: an undated release is often a reissue or a "
            "bootleg (a Patti Page single's search can answer with five undated offers and no "
            "dated single, two of them unofficial), so it never outranks a dated original."
        ),
        interactions=(
            "Applies after Reissues in the single search and the year window; Discogs "
            "searches per single decides whether a later search can still find a dated "
            "release. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it off when undated offers are mostly wrong for your library and you prefer "
            "no Discogs cover to a doubtful one."
        ),
        safety=(
            "An undated release is a candidate like any other; nothing is embedded without the "
            "exact image preview, a verified backup and the write transaction. "
            "Undo needs the saved backup."
        ),
        example=(
            "If all dated pressings were filtered out, this option can still offer an undated "
            "scan after the other choices."
        ),
    ),
    "artwork_discogs_single_year_window": SettingDetails(
        decides=(
            "How many years after the song's original year a Discogs release still counts as "
            "an original pressing. Later releases are left out; those within the window rank by "
            "their distance from the original year, the original year first. The original year "
            "is the candidate's original release date. Every discovery reads it, on every "
            "interface."
        ),
        options=(
            level("0", "Only releases of the original year are offered."),
            level(
                "1-10",
                "A foreign first issue that came out up to this many years later is offered "
                "after the original year's releases.",
            ),
        ),
        default=(
            "2: a foreign first issue often came out a year or two later (Bill Haley's 1955 "
            "German and 1956 Australian 78s of the 1954 single)."
        ),
        interactions=(
            "Also the window in which a dated original ends the search early (Discogs "
            "searches per single, Discogs searches per single). Reissues (Reissues in the "
            "single search) are left out by their marking whatever their year. Not bound into "
            "the Full Auto preview."
        ),
        when_to_change=(
            "Lower it to 0 when only the original year's pressings should be offered; raise it "
            "for songs that reached other countries years later."
        ),
        safety=(
            "The window only decides which releases are offered; every embed needs the exact "
            "image preview, a verified backup and the write transaction. "
            "Undo needs the saved backup."
        ),
        example=(
            "With a two-year window and a 1961 original, a 1963 pressing can qualify. A 1964 "
            "pressing falls outside the window."
        ),
    ),
    "artwork_discogs_single_countries": SettingDetails(
        decides=(
            "With the default order US, UK, a candidate whose MusicBrainz country is Canada is "
            "offered Canadian pressings first, then US and UK ones, among Discogs releases equal "
            "in year and format. Discogs country names, comma-separated, in order of preference; "
            "at most eight, each once. Every discovery reads it, on every interface; the settings "
            "update saves it."
        ),
        options=(
            level(
                "A list such as US, UK, Canada",
                "Those countries' pressings rank first, in that order, after the release's own "
                "country.",
            ),
            level(
                "Empty",
                "Only the release's own country is preferred; other countries keep Discogs' "
                "release order.",
            ),
        ),
        default=(
            "US, UK: many 1950s and 1960s singles were pressed in a dozen countries "
            "in their first year (a 1956 single can have pressings from Spain, New Zealand and "
            "South Africa), and the US or UK first issue is usually the one meant."
        ),
        interactions=(
            "Ranks after the year and the format (a single or a 78 before an EP), before a "
            "stock copy over a promo and the title. Works only with Discogs single releases. "
            "Refused when a name has characters other than letters, spaces, dots, "
            "apostrophes, ampersands and hyphens. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Put your own country first for a library of its singles (for example UK for a "
            "British library); empty it to follow only MusicBrainz's release country."
        ),
        safety=(
            "It only reorders the offers and costs no request; every embed needs the exact "
            "image preview, a verified backup and the write transaction. "
            "Undo needs the saved backup."
        ),
        example=(
            "If the release's own country is Canada, the order US, UK ranks Canada first among "
            "otherwise equal pressings, then the United States, then the UK."
        ),
    ),
    "full_auto_store_graphic_cover": SettingDetails(
        decides=(
            "When Full Auto's best-ranked cover is an Apple or Deezer design no Cover Art Archive "
            "or Discogs image of the release shows, the default keeps the file's current cover and "
            "gives a file without one the graphic. Such a design is a graphic made for the "
            "download store, not the record's sleeve or label. Only a track whose route would "
            "embed a cover is concerned: the file has no cover or its album changes, and the route "
            "is not the identity-only one (which keeps the release and its cover) nor a written "
            "twin's. Every interface that starts Full Auto reads it; the settings update saves it."
        ),
        options=(
            choice(
                "keep_current",
                "Keep the current cover",
                "The file keeps its current cover; a file without a cover gets the graphic. The "
                "item reports `artwork_store_graphic` `kept_current` (or `embedded`) and a "
                "warning; an album change that keeps the previous album's cover is flagged as "
                "Old cover after an album change says.",
            ),
            choice(
                "never_embed",
                "Never embed the store graphic",
                "The current cover stays (`kept_current`, flagged the same way after an album "
                "change) and a file without one stays without (`not_embedded`).",
            ),
            choice(
                "embed",
                "Embed the store graphic",
                "The graphic is embedded as any best-ranked cover, even over a cover a reviewer "
                "wrote.",
            ),
            choice(
                "hold",
                "Hold the whole track for review",
                "The whole track is held: nothing is written, no tags, no name, no cover, no "
                "Plex step. The "
                "outcome is `store_graphic_cover_held`; the track requires attention, joins the "
                "artwork retry list, stays in Review (never settled as Verified correct as is) "
                "and names the values it would have written (`proposed.not_written`). Full Auto "
                "decides it before its own approval, so the track carries no automatic "
                "approval (`recovery_classification.approval` `not_made`); one discovery serves "
                "the decision and the cover step. A reviewer's approval, or one an earlier pass "
                "made, stands (`kept`). The batch counts `store_graphic_cover_held_count`.",
            ),
            choice(
                "hold_cover",
                "Write the tags, hold the cover for review",
                "Only the cover is held: nothing is embedded, the tags are "
                "written as approved, and the track requires attention and joins the artwork "
                "retry list until a reviewer picks a cover (`cover_held`).",
            ),
        ),
        default=(
            "Keep the current cover: a pre-1970 single should not trade its cover for a modern "
            "store design, and a file with no cover still gets one. A saved setting or settings "
            "profile with Hold (`hold`) holds the whole track; choose Write the tags, hold the "
            "cover for review (`hold_cover`) to let the tags through and hold only the cover."
        ),
        interactions=(
            "Only the cover Full Auto ranks itself: a reviewed cover (`artwork_choices`, a "
            "cover decision under Cover decisions) is always the reviewer's, so the next pass "
            "with one writes the held track. A current cover a reviewer wrote with the "
            "cover-only write (or a reviewer's image file) is kept (`kept_reviewed`) unless "
            "the choice is Embed, so a cover-only write answers the hold too. Held tracks' "
            "covers concern tracks with a reviewed cover, which are never held here. Old "
            "cover after an album change decides whether a kept or held cover of an album "
            "change is flagged. Embedding must be on for any cover. The marking comes from "
            "Cover editions' store-graphic rule; Discogs single releases and Linked Discogs "
            "for singles make a real sleeve or label likelier. A Full Auto preview binds a "
            "value other than Keep the current cover, so changing it after the preview "
            "refuses that confirmation ID. The batch reports `store_graphic_cover_counts`."
        ),
        when_to_change=(
            "Choose Embed the store graphic to embed the best-ranked cover whatever its design, "
            "Never embed when you prefer no "
            "cover to a store design, Hold the whole track for review to decide every such "
            "single yourself before anything is written, or Write the tags, hold the cover to "
            "let the tags through and choose only the cover."
        ),
        safety=(
            "No value removes a cover or embeds without the exact image preview, a verified "
            "backup and the write transaction. Undo needs the saved backup. The tags follow "
            "their own evidence rules whatever the value, and a reviewer's approval is never "
            "removed."
        ),
        example=(
            "A 1965 single has a label scan in its tags and the best search result is a store "
            "graphic. Keep the current cover leaves the label scan in place."
        ),
    ),
    "full_auto_store_graphic_album_change": SettingDetails(
        decides=(
            "When Store graphics of pre-1970 singles keeps or holds the old cover in a Full Auto "
            "album change, the default sends the track to attention and the artwork retry list; "
            "the warning-only choice does not. A file retagged from a compilation to its single "
            "keeps the compilation's cover, which Plex shows for the single. Every interface that "
            "starts Full Auto reads it; the settings update saves it."
        ),
        options=(
            choice(
                "flag",
                "Flag it as the previous album's cover",
                "The track requires attention, reports `artwork_stale` (`artwork_stale_reason` "
                "`store_graphic_kept_current` or `store_graphic_cover_held`) with the stale-cover "
                "warning and joins the artwork retry list, as every other route that keeps an old "
                "cover does; the batch counts it in `artwork_stale_count`.",
            ),
            choice(
                "report",
                "Report it in the warning only",
                "Only the store-graphic warning: no attention for a kept cover and no "
                "`artwork_stale`.",
            ),
        ),
        default=(
            "Flag it as the previous album's cover: a kept compilation cover under a single's "
            "album is the same stale cover every other route flags, so it is flagged too and "
            "offered for a cover choice."
        ),
        interactions=(
            "Works only with Keep the current cover, Never embed the store graphic and Write "
            "the tags, hold the cover for review of Store graphics of pre-1970 singles; Hold "
            "the whole track writes nothing, so there is no album change to flag, and Embed "
            "replaces the cover. A cover a reviewer wrote (the cover-only write, "
            "`kept_reviewed`) is the reviewer's and is never flagged. Reporting only: not "
            "bound into the Full Auto preview, so changing it never refuses a confirmation "
            "ID."
        ),
        when_to_change=(
            "Choose Report it in the warning only when you keep compilation covers on purpose "
            "and do not want them in the attention list."
        ),
        safety=(
            "Reporting only: the old cover is never removed and nothing else is written or "
            "skipped whatever the value; a new cover still needs the exact image preview, a "
            "verified backup and the write transaction. Undo needs the saved backup."
        ),
        example=(
            "If an album changes and the previous cover stays under the store-graphic rule, the "
            "default flags that old cover for a later retry."
        ),
    ),
    "reviewed_cover_replace_on": SettingDetails(
        decides=(
            "Whether a reviewed cover replaces the current cover of a kept row: a track whose "
            "reviewer kept the tags (a keep decision) or whose album Full Auto keeps. By "
            "default a reviewed or embedded cover is replaced only when it is wrong or missing, "
            "not merely small or from another edition. A pin may say why it "
            "replaces the cover (`replace_reason`: wrong, missing, small, foreign_edition); "
            "without a reason, a larger rendition of the same picture is only a smaller copy."
        ),
        options=(
            choice(
                "wrong_or_missing",
                "Only when wrong or missing · Recommended",
                "A file without a cover gets the reviewed one; a pin that says wrong or "
                "missing, or another picture, replaces the current cover; a pin that says small "
                "or foreign_edition, or the same picture at another size, leaves it "
                "(`artwork_current_cover_kept`); a small reviewed cover is no upgrade candidate.",
            ),
            choice(
                "also_small_or_foreign",
                "Also when small or another edition's",
                "A kept row's reviewed cover is written in every case, also when the current "
                "cover is only small or another edition's.",
            ),
        ),
        default=(
            "Only when wrong or missing: a correct cover that is merely small or from another "
            "edition is not worth rewriting a kept row, so a reviewed cover replaces only a "
            "wrong or a missing one."
        ),
        example=(
            "A kept row whose file carries a correct 300-pixel front of its album: a 1200-pixel "
            "scan of the same front, or a pin marked small or foreign_edition, leaves the "
            "current cover; a reviewed cover of another picture (the file had a compilation "
            "sleeve) replaces it."
        ),
        interactions=(
            "Cover country only ranks discovered covers; Held tracks' reviewed covers (Held "
            "tracks' covers) writes a keep row's cover at all. Bound into the Full Auto "
            "preview when changed; `artwork.cover_upgrades.*` lists small reviewed covers "
            "only under the other choice."
        ),
        when_to_change=(
            "Choose Also when small or another edition's to let every reviewed cover replace a "
            "kept row's current one."
        ),
        safety=(
            "Keeping the current cover writes nothing. A replacement uses the usual preview, "
            "verified backup and journal. Undo needs the saved backup."
        ),
    ),
    "artwork_original_country_front": SettingDetails(
        decides=(
            "Which country's edition an album's front cover comes from. MusicBrainz's release "
            "group holds the album's editions from every country, and the Cover Art Archive "
            "often has a front of several of them (a Japanese edition with its obi, a German "
            "one with another sleeve). By default the original country's front is preferred, "
            "and another country's issue is used only when nothing else is usable. Discovery "
            "reads the group's dated official editions (one cached MusicBrainz browse, also "
            "used by the reviewer-album search); the album's original country is its earliest "
            "dated edition's. Read by every artwork discovery (Review's covers, the cover "
            "search, Full Auto's recommended cover)."
        ),
        options=(
            choice(
                "original_country",
                "The original country's front · Recommended",
                "A Cover Art Archive front of an edition issued in another country ranks below "
                "every front of the original country's editions and the release group's "
                "representative cover, whatever its agreement or edition tier; it is still "
                "offered, and recommended when nothing else is usable. Store and Discogs images, "
                "whose edition and country are not known, are ranked without this rule.",
            ),
            choice(
                "any_country",
                "Any country",
                "An edition's country does not matter; the edition-aware ranking and "
                "cross-provider agreement decide.",
            ),
        ),
        default=(
            "The original country's front: an album's cover is the front of its original "
            "edition, so another country's issue (with an obi or another sleeve) is used only "
            "when nothing else is usable."
        ),
        example=(
            "Research matched the Japanese 1982 edition of Thriller, whose archive front carries "
            "an obi; the album's earliest edition is the US one of 1982-11-30. With The original "
            "country's front the US edition's front is recommended; with Any country the "
            "Japanese edition's own front leads as the candidate's release. A single whose only "
            "archive front is a UK issue still gets that front."
        ),
        interactions=(
            "Exact album source brings the group's representative cover, which is never "
            "another country's. Edition-aware ranking (Cover editions) then orders the covers "
            "of each country; Discogs singles' pressing countries (Preferred pressing "
            "countries) order a single's Discogs images. A reviewer can choose any cover."
        ),
        when_to_change=(
            "Choose Any country when your library prefers a regional edition's sleeve, or to "
            "save the browse on a slow connection."
        ),
        safety=(
            "Only the order of the offered covers changes. A cover is written after a reviewer's "
            "choice or a Full Auto cover route, with the exact image preview and a verified "
            "backup. Undo needs the saved backup."
        ),
    ),
    "artwork_edition_ranking": SettingDetails(
        decides=(
            "How discovery orders covers of the same album that differ by edition, and so "
            "which cover is recommended: the one the desktop Review preselects and Full Auto "
            "embeds when no cover was chosen. Every discovery reads it (the desktop Review "
            "artwork panel, the cover search and the batch cover search, Process to Approval, "
            "Full Auto) on every interface."
        ),
        options=(
            on(
                "The album's own edition ranks first. A store's explicit or clean edition "
                "(Deezer `explicit_lyrics`, Apple `collectionExplicitness`) that is not the "
                "candidate's ranks below the one that is: the edition the candidate's or the "
                "file's title names ([Explicit], (Clean)), else the one the release's own Cover "
                "Art Archive front shows; without a signal nothing moves. Within one design an "
                "entry titled Remastered, Expanded, Deluxe, Bonus Track Version or Anniversary "
                "ranks below the original edition's copy; an archive scan whose comment names a "
                "sticker, obi or hype sticker ranks down (a comment saying no sticker does not); "
                "a single released by 1969 has its store graphic ranked below the release's own "
                "archive or Discogs image of another design."
            ),
            off(
                "The basic ranking: explicit and clean editions, edition titles within one "
                "design and sticker comments do not move a cover, and a pre-1970 single's "
                "store graphic keeps its place. The edition tiers still apply, tiny scans "
                "still lose to a full-size cover, and a store graphic is still marked "
                "`store_graphic`, which Store graphics of pre-1970 singles acts on in Full "
                "Auto."
            ),
        ),
        default=(
            "On: reviewers chose explicit and clean store editions both ways, so the "
            "edition is never guessed; the ranking follows what the candidate, the file or the "
            "release's own scan shows, and with no signal nothing moves."
        ),
        interactions=(
            "The pre-1970 single rule needs a release image of the single, which Linked "
            "Discogs for singles and Discogs single releases bring in. For a reviewer's "
            "album, a front whose comment names a sticker does not count as a clean original "
            "front, so without another clean front the album group's representative cover and "
            "the Discogs album masters are asked too. Not bound into the Full Auto preview: a "
            "change applies to the next discovery."
        ),
        when_to_change=(
            "Keep it on. Turn it off only to compare with the basic order or when the explicit "
            "and clean ordering keeps preferring the wrong edition for your library; a reviewer "
            "can always choose another cover in Review or in `artwork_choices`."
        ),
        safety=(
            "Ranking only reorders: every candidate stays on offer, a non-front scan is never "
            "recommended, and every embed needs the exact image preview, a verified backup and "
            "the write transaction. Undo needs the saved backup."
        ),
        example=(
            "When the same cover design appears for an original issue and an anniversary "
            "reissue, the original cover can rank first."
        ),
    ),
    "artwork_max_parallel_sources": SettingDetails(
        decides=(
            "At 1, sources and then cover previews run one at a time, so a slow provider delays "
            "the rest toward the 55-second budget; higher values finish sooner over more "
            "simultaneous connections. Every discovery reads it (the desktop Review artwork panel, "
            "the cover search and the batch cover search, Process to Approval, Full Auto) on every "
            "interface."
        ),
        options=(
            level(
                "1",
                "Sources and previews run one at a time: the least concurrent bandwidth and the "
                "slowest search. A slow provider delays the others, so more searches reach the "
                "shared 55-second budget, after which discovery keeps what it already "
                "validated.",
            ),
            level(
                "2-8",
                "Up to that many sources, then previews, at once (never more than the wave "
                "has; with every optional source on it holds up to nine). Higher values finish "
                "a search sooner when several sources are slow, at the cost of more "
                "simultaneous connections; 8 is the maximum.",
            ),
        ),
        default=(
            "6: the always-on first wave (the exact release, the album group, Apple, Deezer and "
            "the folder) starts at once with room for one optional source, while each provider "
            "keeps its own rate limit whatever the value."
        ),
        interactions=(
            "The wave grows with Fanart.tv (Fanart.tv source), TheAudioDB (TheAudioDB "
            "source), Last.fm (Last.fm source) and Plex source. Requests per second still "
            "caps each provider, previews keep their own two-per-second rate, and the rate "
            "limiters are shared by the whole process, so Process to Approval's parallel "
            "track lanes do not raise a provider's request rate either. Not bound into the "
            "Full Auto preview."
        ),
        when_to_change=(
            "Lower it on a slow or metered connection; raise it when several optional sources "
            "are on and searches often end on the time budget."
        ),
        safety=(
            "The value changes only how many requests wait at once, never what is offered: "
            "every provider keeps its rate limit, cache and circuit breaker, previews keep their "
            "byte limits (3 MB each, 12 MB per search), and the ranking is the same whatever "
            "order the sources answer in."
        ),
        example=(
            "With two sources at a time, a search can query a nearby cover source alongside a "
            "slower provider and avoid opening many connections at once."
        ),
    ),
    "fanarttv_enabled": SettingDetails(
        decides=(
            "When on, Fanart.tv offers its covers of the candidate's album group, cached for Cache "
            "retention, and is on Full Auto's allow-list, so one that ranks first can be embedded "
            "unattended. It runs in the first wave when the candidate names an album group, and as "
            "a fallback for a reviewer's album without a clean original front. Every discovery "
            "reads it (the desktop Review artwork panel, the cover search and the batch cover "
            "search, Process to Approval, Full Auto) on every interface."
        ),
        options=(
            on(
                "With a credential reference set, the API key is read from the keyring when "
                "Fanart.tv is asked and the group's covers are offered (answers cached for Cache "
                "retention). Fanart.tv is on Full Auto's allow-list, so its cover can be "
                "embedded unattended when it ranks first. With an empty reference the source is "
                "left out of discovery."
            ),
            off(
                "Fanart.tv is asked only when you test its key; a stored key stays in the keyring."
            ),
        ),
        default=(
            "Off: an optional source that needs your own Fanart.tv API key; all four keyed "
            "artwork sources are off by default."
        ),
        interactions=(
            "Needs a Fanart.tv credential reference with a key stored by Store Key, and "
            "MusicBrainz, which names the group's artist: with MusicBrainz off Fanart.tv is "
            "not asked. Exact album source is the other album-group source; both need a "
            "candidate with a MusicBrainz album group. At most one request per second (capped "
            "by Requests per second, Requests per second), within Parallel source limit; "
            "answers are kept for Cache retention. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it on when you have a Fanart.tv API key and want another source of covers for "
            "albums research matched in MusicBrainz."
        ),
        safety=(
            "Only covers of the exact album group are kept, images come only from "
            "assets.fanart.tv over HTTPS, the key is never stored in settings or profiles, and "
            "every embed needs the exact image preview, a verified backup and the write "
            "transaction. Undo needs the saved backup."
        ),
        title="Fanart.tv source",
        example=(
            "Turn this on to make Fanart.tv covers for the matched MusicBrainz album group "
            "eligible in your next artwork search."
        ),
    ),
    "fanarttv_credential_ref": SettingDetails(
        decides=(
            "Each time discovery calls Fanart.tv, it reads the key stored under a keyring "
            "reference in Windows credential storage; with no reference, Fanart.tv is left out "
            "even when its source is on. The setting holds only the reference, never the key; "
            "every interface reads the same reference, and changing Settings can set it. Choose "
            "Test beside the stored key to check it when Network privacy allows online requests."
        ),
        options=(
            level(
                "Empty",
                "Fanart.tv is left out of discovery even when its source is enabled. Store Key "
                "fills in `keyring:beatneat/fanarttv` before asking for the key.",
            ),
            level(
                "A keyring reference",
                "`keyring:<service>/<name>`: the key stored there is read when Fanart.tv is "
                "asked (a cached answer needs none). When nothing is stored there or the "
                "credential store is unavailable, the source reports failed and the other "
                "sources still answer.",
            ),
        ),
        default=(
            "None (empty): no key is assumed. Store your own Fanart.tv API key with Store "
            "Key, then save the settings to enable the source."
        ),
        interactions=(
            "Read only while Fanart.tv source is on. Machine-local: "
            "settings profiles neither export nor overwrite it."
        ),
        when_to_change=(
            "Set it (with Store Key) when you enable Fanart.tv; change it only to point at a key "
            "stored under another keyring name."
        ),
        safety=(
            "Settings accept only a `keyring:` reference, so a key typed into the field is "
            "refused rather than saved; the secret never enters the settings database or a "
            "settings profile."
        ),
        title="Fanart.tv credential reference",
        example=(
            "If Fanart.tv is enabled and its credential reference is empty, discovery skips it "
            "and can still offer other sources."
        ),
    ),
    "theaudiodb_enabled": SettingDetails(
        decides=(
            "Whether artwork discovery searches TheAudioDB for the candidate's album by "
            "artist and album (no song-title fallback) and keeps only albums whose artist and "
            "album names match the candidate's tightly; a candidate without an album gets "
            "nothing from it. It runs in the first wave of every discovery (the desktop "
            "Review artwork panel, the cover search and the batch cover search, Process to "
            "Approval, Full Auto) on every interface."
        ),
        options=(
            on(
                "With a credential reference set, the key is read from the keyring when "
                "TheAudioDB is asked and the matching album's covers are offered. Like Apple's "
                "and Deezer's, a cover whose album artist is another act is marked "
                "`another_act` when the candidate has no MusicBrainz release or album group, and "
                "is never "
                "recommended. TheAudioDB is on Full Auto's allow-list. With an empty reference "
                "the source is left out."
            ),
            off(
                "TheAudioDB is asked only when you test its key; a stored key stays in the keyring."
            ),
        ),
        default="Off: an optional source that needs your own TheAudioDB API key.",
        interactions=(
            "Needs a TheAudioDB credential reference. Last.fm (Last.fm source) is the other "
            "keyed album search. At most one request per second (capped by Requests per "
            "second, Requests per second), within Parallel source limit; answers are kept for "
            "Cache retention. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it on when you have a TheAudioDB key and the Cover Art Archive, Apple and "
            "Deezer often miss your albums."
        ),
        safety=(
            "Only tight artist and album matches are kept, images come only from TheAudioDB's "
            "album image path over HTTPS, and every embed needs the exact image preview, a "
            "verified backup and the write transaction. Undo needs the saved backup."
        ),
        title="TheAudioDB source",
        example=(
            "With this on, a matched Alder album named Coastlines can receive a TheAudioDB "
            "cover candidate when both names agree."
        ),
    ),
    "theaudiodb_credential_ref": SettingDetails(
        decides=(
            "Where the TheAudioDB API key is kept: a keyring reference that discovery "
            "resolves from Windows credential storage whenever it calls TheAudioDB. The "
            "setting holds only the reference, never the key; every interface reads the same "
            "reference, and changing Settings can set it."
            " Choose Test beside the stored key to check it when Network privacy allows "
            "online requests."
        ),
        options=(
            level(
                "Empty",
                "TheAudioDB is left out of discovery even when its source is enabled. Store Key "
                "fills in `keyring:beatneat/theaudiodb` before asking for the key.",
            ),
            level(
                "A keyring reference",
                "`keyring:<service>/<name>`: the key stored there is read when TheAudioDB is "
                "asked (a cached answer needs none); it must be letters and digits, at most 128. "
                "When nothing usable is stored there or the credential store is unavailable, the "
                "source reports failed and the other sources still answer.",
            ),
        ),
        default=(
            "None (empty): no key is assumed. Store your own TheAudioDB API key with Store "
            "Key, then save the settings to enable the source."
        ),
        interactions=(
            "Read only while TheAudioDB source is on. Machine-local: "
            "settings profiles neither export nor overwrite it."
        ),
        when_to_change=(
            "Set it (with Store Key) when you enable TheAudioDB; change it only to point at a "
            "key stored under another keyring name."
        ),
        safety=(
            "Settings accept only a `keyring:` reference, so a key typed into the field is "
            "refused rather than saved; the secret never enters the settings database or a "
            "settings profile."
        ),
        title="TheAudioDB credential reference",
        example=(
            "A reference that the credential store cannot resolve leaves TheAudioDB unavailable "
            "for discovery. Other providers can still return images."
        ),
    ),
    "lastfm_enabled": SettingDetails(
        decides=(
            f"{LASTFM_ARTWORK_WARNING} {LASTFM_PERSONAL_USE} "
            f"Read the Last.fm API terms at {LASTFM_API_TERMS_URL}"
        ),
        options=(
            on(
                "When online lookups are allowed and you have stored your key, BeatNeat asks "
                "Last.fm for covers matching the exact artist and album. The largest images "
                "appear first. Full Auto can use a matching cover without a separate choice."
            ),
            off("Cover searches leave out Last.fm. You can still test your stored key."),
        ),
        default="Off. BeatNeat keeps the choice you saved in an earlier version.",
        interactions=(
            "Network privacy controls online lookups. BeatNeat sends at most one request "
            "per second to Last.fm. The separate setting for genre tags stays off while "
            "Last.fm approval is pending."
        ),
        when_to_change=(
            "Only desktop Settings can switch this on. Read the warning before you decide. "
            "Cancel leaves it off. You can switch it off without answering a question."
        ),
        safety=(
            "Switching this on does not write music files. Embedding a cover requires an "
            "exact preview and a verified backup. Undo needs the saved backup."
        ),
        title="Last.fm source",
        example=(
            "If a profile would turn on Last.fm covers, BeatNeat leaves them off and "
            "imports the other preferences."
        ),
    ),
    "lastfm_credential_ref": SettingDetails(
        decides=(
            "Where BeatNeat finds your Last.fm API key in this computer's credential store. "
            f"{LASTFM_PERSONAL_USE} Read the Last.fm API terms at {LASTFM_API_TERMS_URL}"
        ),
        options=(
            level(
                "Empty",
                "BeatNeat skips Last.fm cover searches even if the source is on.",
            ),
            level(
                "A keyring reference",
                "Choose Change to store your key. BeatNeat uses the reference to find it "
                "when a request needs it.",
            ),
        ),
        default="Empty. BeatNeat does not include a Last.fm key.",
        interactions=(
            "Test checks your key when Network privacy allows online requests. "
            "It does not show Last.fm data or switch on covers."
        ),
        when_to_change=(
            "Choose Change to replace a key or store one for the first time. "
            "Save Settings to keep the reference on this computer."
        ),
        safety=(
            "BeatNeat saves only a `keyring:` reference in Settings. Profiles never carry "
            "the key or its reference."
        ),
        title="Last.fm credential reference",
        example=(
            "You can leave covers off and choose Test to check whether Last.fm accepts your key."
        ),
    ),
    "brave_image_search_enabled": SettingDetails(
        decides=(
            "Whether discovery falls back to Brave Image Search when every other source found "
            "nothing: a strict SafeSearch query for the quoted artist and album (else the "
            'song title) plus "album cover", keeping at most eight results whose title or '
            "description names both, at least 300 px on the short side and nearly square "
            "(aspect 0.75-1.33). Candidates are marked for manual review, their previews come "
            "through Brave's image proxy and the source page is shown as provenance. Every "
            "discovery reads it (the desktop Review artwork panel, the cover search and the "
            "batch cover search, Process to Approval, Full Auto) on every interface."
        ),
        options=(
            on(
                "With a credential reference set, Brave is asked once all other sources, "
                "including the folder, Plex, the deeper edition search and the linked Discogs "
                "releases, returned no image, at most two requests per second (capped by "
                "Requests per second, Requests per second); its candidates appear in Review "
                "as manual web candidates. Full Auto never embeds a Brave cover it was not "
                "given in `artwork_choices`, and a given one only while Web fallback policy "
                "is on."
            ),
            off(
                "Brave is asked only when you test its key; a discovery that found nothing ends "
                "without a candidate, and Full Auto keeps the current cover (`no_safe_candidate`)."
            ),
        ),
        default=(
            "Off: broad web results are less authoritative than exact album sources, and the "
            "source needs your own Brave Search API key."
        ),
        interactions=(
            "Needs a Brave Image Search credential reference. Any image from another source "
            "keeps it from running, a folder or Plex cover included (Local source, Plex "
            "source). Web fallback policy decides whether Full Auto may embed a reviewed "
            "Brave cover. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it on for releases no catalog knows (bootlegs, private pressings) and look at "
            "each candidate carefully; a reviewer's own image file or URL (Choose Image File, "
            "Use Image URL) is the alternative."
        ),
        safety=(
            "Strict SafeSearch is always on, the query carries only the artist and the album or "
            "title, images are fetched only from Brave's image proxy over HTTPS, and an "
            "unreviewed web result is never embedded automatically."
        ),
        title="Brave Image Search source",
        example=(
            "When other sources find nothing for Alder's Coastlines, a Brave result can appear "
            "in Review with its source page."
        ),
    ),
    "brave_search_credential_ref": SettingDetails(
        decides=(
            "Where the Brave Search API key is kept: a keyring reference that discovery "
            "resolves from Windows credential storage whenever it calls Brave Image Search, "
            "and sends only in the request's subscription-token header. The setting holds "
            "only the reference, never the key; every interface reads the same reference, and "
            "changing Settings can set it."
            " Choose Test beside the stored key to check it when Network privacy allows "
            "online requests."
        ),
        options=(
            level(
                "Empty",
                "Brave Image Search is left out of discovery even when its source is enabled. "
                "Store Key fills in `keyring:beatneat/brave` before asking for the key.",
            ),
            level(
                "A keyring reference",
                "`keyring:<service>/<name>`: the key stored there is read when Brave is asked "
                "(a cached answer needs none). When nothing is stored there or the credential "
                "store is unavailable, the fallback reports failed and the discovery keeps "
                "what it found.",
            ),
        ),
        default=(
            "None (empty): no key is assumed. Store your own Brave Search API key with Store "
            "Key, then save the settings to enable the source."
        ),
        interactions=(
            "Read only while Brave Image Search source is on. "
            "Machine-local: settings profiles neither export nor overwrite it."
        ),
        when_to_change=(
            "Set it (with Store Key) when you enable Brave Image Search; change it only to "
            "point at a key stored under another keyring name."
        ),
        safety=(
            "Settings accept only a `keyring:` reference, so a key typed into the field is "
            "refused rather than saved; the secret never enters the settings database or a "
            "settings profile."
        ),
        title="Brave Image Search credential reference",
        example="An empty reference keeps Brave out of the search even if the fallback is enabled.",
    ),
    "allow_web_artwork_in_full_auto": SettingDetails(
        decides=(
            "When on, Full Auto embeds a Brave Image Search image a reviewer picked, given as an "
            "artwork choice or recorded as a cover decision; off, the item needs attention and the "
            "cover waits for Review. Unattended, Full Auto embeds only from the Cover Art Archive, "
            "Apple, Deezer, Discogs, Fanart.tv, TheAudioDB and Last.fm; this setting adds reviewed "
            "web-search covers only. Full Auto, a held track's cover-only write and the cover "
            "retries (the cover retry preview and confirmation) read it; manual Review, the cover "
            "write and the cover-only write do not."
        ),
        options=(
            on(
                "A reviewed Brave cover is embedded like any reviewed cover: found again by its "
                "provider and image ID, or downloaded from its reviewed URL with a matching "
                "SHA-256. An unreviewed Brave recommendation, and any folder, sibling or Plex "
                "cover, still needs manual Review."
            ),
            off(
                "A reviewed Brave cover is not embedded: the item reports "
                "`artwork_choice_not_applied` with reason `provider_not_allowed` and needs "
                "attention; embed the cover from Review instead."
            ),
        ),
        default=(
            "Off: broad web results are less authoritative than exact album sources, so a web "
            "cover stays a manual Review decision unless you opt in."
        ),
        interactions=(
            "Bound into the Full Auto preview and the cover-retry confirmation, so changing "
            "it invalidates a pending confirmation ID. It matters only with Brave Image "
            "Search (Brave Image Search source), the only web-search source. Full Auto itself "
            "needs Embedding; a held track's cover follows Held tracks' covers, and recorded "
            "cover decisions follow Cover decisions."
        ),
        when_to_change=(
            "Turn it on when you review Brave covers in a pre-review (the batch cover search) "
            "or record cover decisions and want Full Auto to write them; leave it off when "
            "web covers should only ever be embedded from Review."
        ),
        safety=(
            "Full Auto never embeds an unreviewed web result or a folder, sibling or Plex "
            "cover, whatever the value. A reviewed web cover is written only with the bound "
            "preview, a verified backup and the write transaction. Undo needs the saved backup."
        ),
        example=(
            "You explicitly chose a Brave image in Review. With this on, Full Auto can embed "
            "that approved image when its identity still matches."
        ),
    ),
    "artwork_max_dimension": SettingDetails(
        decides=(
            "The largest width or height a cover is embedded at. An image whose width and "
            "height are both within the maximum is embedded as downloaded, unless the file's "
            "format needs another image type (the automation path also turns an opaque PNG or "
            "WebP over 1.5 MB into JPEG); a larger one is scaled down proportionally so its "
            "longer side equals the maximum and re-encoded at quality 92 (JPEG, or PNG for "
            "most PNG and WebP covers). Every embed reads it: the desktop Review (Embed "
            "selected artwork, Approve & Apply with a selected cover), the cover write, the "
            "cover-only write, the cover retries and Full Auto, on every interface. Discovery "
            "and its previews do not."
        ),
        options=(
            level(
                "300-1,999",
                "Compact covers (1,000 px is the compact choice): most provider originals are "
                "scaled down, so each tagged file is smaller, at the cost of detail on large "
                "screens.",
            ),
            level(
                "2,000-4,999",
                "Balanced (2,000) to high quality (3,000): only large scans and store masters "
                "are scaled.",
            ),
            level(
                "5,000-10,000",
                "Nearly every cover is embedded at its downloaded size; tags grow large and "
                "some players handle such covers poorly.",
            ),
        ),
        default=(
            "3,000 px, the high-quality size of the Settings guidance: most covers are "
            "embedded as downloaded while very large scans are capped."
        ),
        interactions=(
            "Bound into the Full Auto preview and the cover-retry confirmation, so changing "
            "it invalidates a pending confirmation ID. An the cover write preview already "
            "holds its scaled image (its plan names the maximum), so a change applies from "
            "the next preview. A reviewed cover's SHA-256 may match the download or the "
            "embedded rendition. Embedding decides whether these operations may run."
        ),
        when_to_change=(
            "Lower it (1,000-2,000) when file size matters, for example for a portable player "
            "or a large library on a small disk; raise it only when you view covers very large "
            "and your players accept them."
        ),
        safety=(
            "Scaling keeps the aspect ratio and never touches text tags or audio. The decode "
            "limits (16,384 px a side, 40 MP, 25 MB download) apply whatever the maximum, and "
            "every embed needs a preview and a verified backup. Undo needs the saved backup."
        ),
        example=(
            "A limit of 2,000 pixels scales a 3,000 by 1,500 picture to 2,000 by 1,000 before "
            "embedding it."
        ),
    ),
    "embed_artwork": SettingDetails(
        decides=(
            "Whether the cover-writing operations may run. Off, Embed selected artwork in the "
            "desktop Review, the cover write and the cover-only write refuse with a message "
            "to enable artwork embedding (Settings > Covers and art > Writing covers), a "
            "cover retry fails with it, Full Auto Process (the Full Auto preview and "
            "confirmation, the desktop button) is blocked and names this setting, and the "
            "desktop's Apply and Approve & Apply write only the tags of a track whose cover a "
            "reviewer selected: the confirmation lists the cover as not embedded. Discovery "
            "and the Review artwork panel work either way, and a cover selected while it is "
            "off stays the approved choice. Desktop, CLI, HTTP API and MCP read the same "
            "saved setting (changing Settings)."
        ),
        options=(
            on(
                "Covers can be written: a chosen cover through Embed selected artwork or the "
                "cover write (the exact album cohort, or `scope` exact), the selected cover "
                "Apply and Approve & Apply embed after the tags, cover-only writes, and Full "
                "Auto, which embeds the best-ranked allowed cover when the file has no cover "
                "or its album changes, and a reviewed cover (`artwork_choices`) on a kept "
                "album too."
            ),
            off(
                "Those operations refuse before anything is written, Full Auto cannot run, and "
                "Apply and Approve & Apply write a reviewed track's tags without its selected "
                "cover. Covers already embedded stay as they are. Turning this off does not "
                "block Undo of earlier artwork writes if you kept the backups."
            ),
        ),
        default=(
            "Off: writing covers changes files, so it is an explicit opt-in. Safe Mode also "
            "turns it off for that desktop session."
        ),
        interactions=(
            "Full Auto Process requires it together with Network privacy and a Backup "
            "directory, which every embed needs too. Bound into the Full Auto preview and the "
            "cover-retry confirmation, so changing it invalidates a pending confirmation ID. "
            "How covers are written follows Maximum dimension (Maximum dimension (px)), "
            "Replacement prompt and Web fallback policy."
        ),
        when_to_change=(
            "Turn it on once a Recovery folder is set and covers should be written, from "
            "Review or by Full Auto; turn it off to keep the artwork side read-only while you "
            "only look at covers."
        ),
        safety=(
            "On never embeds anything by itself: every embed needs a chosen or recommended "
            "cover, the exact image preview bound to its SHA-256, a verified backup and the "
            "write transaction. Embed and cover-only writes change only the cover. "
            "Undo needs the saved backup."
        ),
        example=(
            "With embedding off, you can still search for a cover and select it. Apply writes "
            "the approved tags while the selected cover stays unembedded."
        ),
    ),
    "artwork_selection": SettingDetails(
        decides=pages.COVER_SELECTION_HELP(),
        options=(
            choice("ranked", pages.COVER_RANKED(), pages.COVER_RANKED_HELP()),
            choice("manual", pages.COVER_MANUAL(), pages.COVER_MANUAL_HELP()),
            choice("high_confidence", pages.COVER_CONFIDENT(), pages.COVER_CONFIDENT_HELP()),
        ),
        default=pages.COVER_RANKED_HELP(),
        interactions=pages.COVER_REPLACEMENT_HELP(),
        when_to_change=pages.COVER_MANUAL_HELP(),
        safety=pages.COVER_PROTECTED(),
        example=pages.COVER_EXAMPLE_MATCH(),
    ),
    "artwork_replacement": SettingDetails(
        decides=pages.COVER_REPLACEMENT_HELP(),
        options=(
            choice("higher_confidence", pages.COVER_MATCH(), pages.COVER_MATCH_HELP()),
            choice("better_quality", pages.COVER_QUALITY(), pages.COVER_QUALITY_HELP()),
        ),
        default=pages.COVER_MATCH_HELP(),
        interactions=pages.COVER_CONFIDENT_HELP(),
        when_to_change=pages.COVER_QUALITY_HELP(),
        safety=pages.COVER_PROTECTED(),
        example=pages.COVER_EXAMPLE_MATCH(),
    ),
    "artwork_scope": SettingDetails(
        decides=pages.COVER_DECIDES(),
        options=(
            choice("ask", pages.COVER_ASK(), pages.COVER_QUESTION()),
            choice("selected", pages.COVER_SELECTED(), pages.COVER_ONLY()),
            choice("album", pages.COVER_ALBUM(), pages.COVER_OFFER()),
        ),
        default=pages.COVER_QUESTION(),
        interactions=pages.COVER_LIBRARY(),
        when_to_change=pages.COVER_OFFER(),
        safety=pages.COVER_SAFETY(),
        example=pages.COVER_EXAMPLE(),
    ),
    "confirm_artwork_replacement": SettingDetails(
        decides=(
            "When on, Embed selected artwork in Review first opens a dialog naming the file, its "
            "exact-album tracks, how many cover frames are replaced and what stays unchanged (text "
            "tags, audio, path); Cancel leaves the files as they were. The dialog also says when "
            "tracks without a cover get one and lists the backup and write steps. Only that "
            "desktop button reads it; Approve & Apply with a selected cover, the cover write "
            "(which has its own preview and confirmation ID) and Full Auto do not."
        ),
        options=(
            on(
                "The dialog appears before every Embed selected artwork, also when the tracks "
                "have no cover yet; Cancel leaves the files unchanged and records the "
                "cancellation in the activity."
            ),
            off(
                "Embed checks the source and recovery space in the background. It still asks "
                "for confirmation if it will create image files in the album folder."
            ),
        ),
        default=(
            "Off. Clicking Embed is enough unless it will create image files in the album "
            "folder. BeatNeat still checks the source, verifies the backup and records the write."
        ),
        interactions=(
            "Applies only while Embedding is on. Full Auto's own desktop confirmation is Full "
            "Auto confirmation."
        ),
        when_to_change=(
            "Turn it on when a second look at the scope helps, for example when several people "
            "use the desktop or covers are often replaced across whole albums."
        ),
        safety=(
            "With or without the dialog, Embed revalidates each exact source, creates and "
            "verifies a backup for every file and writes through a staged copy. Full file "
            "backup keeps the original for Undo, even after a restart. Database history only "
            "saves the old cover for Undo before releasing the temporary backup."
        ),
        example=(
            "With this on, Embed selected artwork shows how many matching tracks already have a "
            "cover before you confirm the write."
        ),
    ),
    # 0.7.87: the Discogs sources of a candidate's discovery.
    "artwork_candidate_discogs_sources": SettingDetails(
        decides=(
            "By default a reviewer's discovery also asks the linked Discogs releases however many "
            "images were already found, the album masters and the pre-1970 single search, while "
            "research and Full Auto's own discoveries keep their pace. The linked releases are "
            "those MusicBrainz links from the candidate's releases, the album masters are found by "
            "its album artist and year with another act's master left out, and the single search "
            "covers a release before 1970 because a 78 is often filed as an album."
        ),
        options=(
            choice(
                "review_discovery",
                "A reviewer's discovery",
                "the cover search and the batch cover search with a candidate, and Review's "
                "artwork search on the desktop, ask them; research and Full Auto's own "
                "discoveries do not (their speed is unchanged).",
            ),
            choice(
                "always",
                "Every discovery",
                "Research (Process To Approval) and Full Auto's own discoveries ask them too: "
                "up to three more rate-limited lookups per album for linked releases, one or "
                "two master searches and the single searches.",
            ),
            choice(
                "never",
                "Never",
                "A candidate's discovery asks linked releases only below three covers or for a "
                "single, an EP or a release before 1970 (Linked Discogs for singles), and never "
                "the album masters.",
            ),
        ),
        default=(
            "A reviewer's discovery: the originals of tracks held for no cover are often found "
            "only through these Discogs sources, which otherwise only a reviewer's album search "
            "(`reviewer_values`) asks; a reviewer looks at every candidate anyway, while "
            "research and Full Auto keep their pace."
        ),
        example=(
            "Jimmy Witherspoon's I Couldn't Believe My Eyes (1973): its candidate's discovery "
            "found three covers of the 1998 CD and stopped; the BluesWay BLS-6059 LP front is "
            "on the Discogs master, which the album-master search offers. The Tijuana Jail "
            "(1959) gets its Capitol EP front from the linked Discogs release."
        ),
        interactions=(
            "Needs the Discogs catalog and its token (Discogs catalog); Discogs single "
            "releases must be on for the single search; Discogs: search the A-side adds the "
            "A-side title. An explicit `include_linked_discogs` false still keeps the linked "
            "releases out of one search."
        ),
        when_to_change=(
            "Choose Every discovery when Full Auto writes albums whose originals are mostly on "
            "Discogs (pre-LP singles, small labels) and the extra requests are acceptable; "
            "Never to keep every candidate's discovery to the linked releases it asks below "
            "three covers or for singles, without the album masters."
        ),
        safety=(
            "Discovery writes nothing: a Discogs image is offered like any candidate, ranked by "
            "the edition rules and embedded only through a reviewed pin or Full Auto's own "
            "cover rules, with the image checks, backup and verification. Undo needs the saved "
            "backup."
        ),
    ),
    "artwork_a_side_album_search": SettingDetails(
        decides=(
            "When on, a candidate's discovery and a reviewer's album search also try the part "
            "before a spaced slash, so a B-side's track finds a single Discogs lists under its "
            "A-side alone."
        ),
        options=(
            on(
                "Both titles are searched: the B-side's track finds its single by the A-side "
                "title Discogs lists it under.",
            ),
            off("Only the full title (and the song's own title for the single search)."),
        ),
        default=(
            "On: Discogs often lists a two-sided single under its A-side title alone; "
            "Parlophone 45-R 4708 and Decca 18699, for example, are found only with the A-side "
            "title as the album."
        ),
        example=(
            "Perry Como's Love Letters, the B-side of Till the End of Time / Love Letters "
            "(Decca 18699, 1945): Discogs lists the 78 as Till the End of Time, so the single "
            "search for Love Letters and the album-master search for the full title find "
            "nothing, and the search for the A-side finds the label scan. AC/DC Live or "
            "Either/Or (a slash without spaces) is one title, never split."
        ),
        interactions=(
            "Read by the Discogs single search (Discogs single releases) and the album "
            "masters of a reviewer's album or, with Candidate covers: Discogs sources, of a "
            "candidate's album. Each extra search keeps the Discogs rate limit and its cache."
        ),
        when_to_change=(
            "Turn it off to search only the full title and save the extra Discogs search for "
            "each two-sided single title."
        ),
        safety=(
            "Discovery writes nothing; another act's single or master of the same title is "
            "always left out, and every offered image is embedded only through the usual cover "
            "rules and checks."
        ),
    ),
    # 0.7.94: a Discogs album master credited to Various Artists.
    "artwork_discogs_various_artists_master": SettingDetails(
        decides=(
            "Whether a Discogs album master credited to Various Artists is the album's own cover "
            "when it carries the album's title (a presenter's prefix such as Bazmark Inq. "
            "Presents does not count) and was first released in the album's own year. Discogs "
            "credits an act-presented compilation to Various when its first edition did, while "
            "MusicBrainz credits the act; such a master is never found by the act's name, so the "
            "album is then also searched on Discogs as free text (the act and the title, one more "
            "request when the act's own masters gave nothing). Applies to a reviewer's album "
            "search and, with Candidate covers: Discogs sources, to a candidate's discovery."
        ),
        options=(
            choice(
                "same_year",
                "The album's own when of the album's year",
                "The master is offered and may be recommended like the act's own master; one of "
                "another year, or any when the album has no year, stays another act's album.",
            ),
            choice(
                "another_act",
                "Another act's album",
                "A Various Artists album of the act's title is another act's (the another-act "
                "check) and is not offered; no free-text search is made.",
            ),
        ),
        default=(
            "The album's own when of the album's year: otherwise an act-presented compilation "
            "such as Baz Luhrmann's Something for Everybody gets no cover while MusicBrainz is "
            "unavailable, although Discogs holds its 1997 Australian front on the master."
        ),
        example=(
            "Baz Luhrmann's Something for Everybody (1997): Discogs master 278046 is Various - "
            "Bazmark Inq. Presents Something For Everybody (Music From The House Of Iona) (1997, "
            "Australia); the master search by artist finds nothing, the free-text search finds "
            "it, and it is offered as the album's front. Gabrielle's Find Your Way (1993): a "
            "Various Artists Find Your Way of another year stays another act's album."
        ),
        interactions=(
            "Read by the Discogs album-master search: a reviewer's album without a clean "
            "Cover Art Archive front of its original edition, and a researched candidate's "
            "album with Candidate covers: Discogs sources. Apple and Deezer albums credited "
            "to Various Artists stay another act's (they carry no year). Needs the Discogs "
            "catalog and its token (Discogs catalog)."
        ),
        when_to_change=(
            "Choose Another act's album to treat every Various Artists master as another act's "
            "album and make no free-text Discogs search."
        ),
        safety=(
            "Discovery writes nothing; every offered cover is pre-reviewed and embedded only "
            "through the usual cover rules and checks. The free-text search keeps the Discogs "
            "rate limit, its cache and the HTTPS-only provider policy."
        ),
    ),
}
