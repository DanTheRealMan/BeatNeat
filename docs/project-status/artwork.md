# Artwork

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [The write path and recovery](the-write-path-and-recovery.md) · Next: [Duplicates](duplicates.md)

| Capability | Current behavior |
|---|---|
| Cover choice | Best ranked keeps existing behavior. Manual and automatic with high confidence require a picture choice for mixed albums. Full Auto checks an exact original front before using either automatic replacement reason. |
| Discovery | `artwork.discover` and `artwork.discover_many` search Cover Art Archive, Apple, Deezer, Discogs, local folder and sibling art, optional Plex posters and optional keyed providers, ranked best first |
| Local Kodi album covers | A saved Review JPEG can be shared as a folder picture with an exact replacement preview, verified recovery and individual Undo. New pictures saved together can be undone as one matching subset in Activity. A cache refresh shows replacements. New pictures need a folder scan, offered separately for the verified saves. |
| Artist images | Exact MusicBrainz album artist portraits from Fanart.tv, TheAudioDB and opt-in Wikimedia Commons, with visible licence, verified artist-folder or Plex poster writes, and Undo |
| Embedding | `artwork.embed.preview` / `.execute` embed validated originals for the file or its album cohort (`scope` = `cohort` or `exact`); `artwork.undo` |
| Apple storefront | `artwork_storefront_country` selects a country for Apple cover and exact collection search. Blank uses the usual fallback. |
| Full-size Folder originals | `artwork_preserve_capped_originals` can create a byte-identical Folder image in a manual cover write or reuse one already there. Full Auto requires an existing original. |
| Back and disc images | `artwork_save_back_cover` and `artwork_save_disc_images` offer files from the selected Cover Art Archive release. Preview lists each path and Undo reverses creation. Both settings default off. |
| Reviewer covers | A reviewer's image file or HTTPS URL, a reviewed-cover store pin or a discovered image, checked by SHA-256 and perceptual hash |
| Cover-only writes | `artwork.cover_only.preview` / `.execute` change only the cover, without a Review candidate |
| Cover retries | `artwork.cover_retries.list`, `.preview`, `.execute`, `.dismiss` retry reviewed covers that could not be fetched |
| Cover upgrades | `artwork.cover_upgrades.list` / `.check` revisit representative and below-preferred-size covers |
| Representative covers | `artwork.discover_representative` finds the act's nearest album, a picture of the act, free-licensed theme images or a generated text cover. The optional show poster search requires an exact act, venue and date and a compatible Commons licence. |
| Generated covers | `artwork.generated.render` draws deterministic text covers |
| Folder art | `library.folder_art.audit`, `.quarantine.preview` / `.execute`, `.restore`, and `plex.folder_art.repair.*` handle mixed-album folder images |

<details>
<summary>Discovery and ranking</summary>

- **Sources.** The first wave runs Cover Art Archive (exact release and release group), folder and
  sibling art, Plex, Apple, strictly matched Deezer and enabled catalogs in parallel
  (`artwork_max_parallel_sources` 6, 1-8); exact-song recovery precedes broad album and storefront
  fallbacks; fewer than three structured choices continue into editions and linked catalogs (a
  bounded MusicBrainz release-group edition fallback). Optional providers are off by default
  (`fanarttv_enabled`, `theaudiodb_enabled`, `lastfm_enabled`, `brave_image_search_enabled`) with
  keyring references; preview CDNs have an independent two-requests-per-second rate and a shared 48
  MB validated-image LRU. Apple requests a validated 3000-pixel original; Apple previews are 600 px,
  and Apple's 100 px preview of a full-resolution master is not treated as a tiny scan. Generic
  local `folder.jpg`/`cover.jpg` candidates need an album-identifying directory; a mixed bucket
  cannot give one image to every track, while exact tagged same-album sibling art stays eligible. A
  Plex poster is a source only with `artwork_plex_source_enabled` (off) and needs the Plex album to
  carry the candidate's album title and an album artist that is not another act.
- **Last.fm covers.** [The image terms](../user-guide/providers-and-accounts.md#lastfm-covers)
  appear before turning this source on in desktop Settings. Clients and profile imports can
  turn it off. Turning it on requires desktop confirmation. Previews include linked credits.
- **Own cover.** Discovery never offers a folder, sibling or Plex cover whose preview is the file's
  own embedded front cover (same SHA-256 or difference hash within 8); `source_outcomes` name
  "<source> own cover".
- **Identity.**
  - Catalog identity normalizes "Mike + The Mechanics", "Mike & The Mechanics" and "Mike and The
    Mechanics" alike and treats an optional leading "The" on an exact album as equivalent; cache
    generations keep older empty results from hiding corrected searches.
  - With MusicBrainz release context an Apple or Deezer album credited to another act is dropped
    (`artwork_names_another_act`, `tags_name_another_act`).
  - Without it (values approved without `release_candidate_id`, catalog-only proposals), a cover
    from a catalog searched by album title (Apple, Deezer, Last.fm, TheAudioDB) whose album artist
    is another act is marked `another_act`: ranked after the act's own fronts, never recommended,
    not counted toward the three structured covers, labeled "another act's album" in the gallery,
    and Full Auto keeps the current cover.
  - Spelling and style variants, a featured guest, an "& His Orchestra" accompaniment, a duet
    keeping the act (`credits_name_same_act`) or a MusicBrainz alias count as the same act; Cover
    Art Archive, Discogs, Fanart.tv, folder, Plex and web covers, a generic candidate artist,
    soundtracks and compilations and an exact Apple collection are never marked. Rationale:
    Apple's album-title fallback answers with any act's album of a multi-word title.
  - Apple fallback checks one more storefront for exact independent or tribute albums when the
    canonical album artist differs from a featured performer.
- **Ranking.** Only front-typed covers are recommended; no front means nothing is recommended; Cover
  Art Archive disc, back, booklet and obi images are never recommended; a label scan is offered,
  never recommended. A front another provider independently matches outranks single-provider picks
  (consensus); a store digital master outranks a physical scan of the same design; a tiny scan
  yields to a larger copy. Edition-aware ranking (`artwork_edition_ranking`, on): Deezer
  `explicit_lyrics` and Apple `collectionExplicitness` set `explicitness`, and the other
  explicit/clean edition ranks below the candidate's; within one design Remastered, Expanded,
  Deluxe, Bonus Track Version and Anniversary entries, single/EP/reissue designs and sticker or obi
  scans rank below the original; a pre-1970 single's store graphic ranks below the release's own
  archive or Discogs image. The original country's front wins (`artwork_original_country_front` =
  `original_country`).
- **Discogs.**
  - `include_linked_discogs` on discovery (default from `artwork_include_linked_discogs`, off) asks
    up to three linked Discogs releases (the candidate's, its editions', the album group's) through
    Discogs' limit, cache and token.
  - A single, EP or pre-1970 release always asks its linked Discogs releases
    (`artwork_linked_discogs_for_singles`, on; `linked_discogs_reason`); its 7-inch, 10-inch, 45
    and 78 rpm releases are searched by artist and song (`artwork_discogs_single_search`, on; needs
    the Discogs catalog and token) with format-filtered queries first (`format=Shellac` with the
    original year up to 1959, `format=Single` with its year, the unfiltered query, then 78s of any
    year) within `artwork_discogs_single_requests` (3, 1-6); title variants match; unofficial
    releases are never offered; one cache entry per query (`single-release-search:v2:`).
  - Ranking leaves out reissues when the year is known (`artwork_discogs_single_offer_reissues`,
    off) and later pressings beyond `artwork_discogs_single_year_window` (2), offers undated
    releases only as a last resort (`artwork_discogs_single_offer_undated`, on), puts EPs after
    singles (`artwork_discogs_single_eps` = `after_singles`), prefers the release's own country
    then `artwork_discogs_single_countries` (`US, UK`), and stock copies before promos; another
    act's single is left out.
  - With a candidate, discovery asks the linked releases, the album masters and the single search
    for a release before 1970 (`artwork_candidate_discogs_sources` = `review_discovery`); "A / B"
    releases are searched by their A side (`artwork_a_side_album_search`, on); presenter-titled
    albums and Various Artists Discogs masters of the album's year are found
    (`artwork_discogs_various_artists_master` = `same_year`).
- **Store graphics.** A store image whose design no release image shows is marked `non_original`
  `store_graphic`; it is still offered and still recommended when nothing else is. A cover a
  reviewer chose (a cover-only write, a reviewer's image file or, since 0.8.37, a reviewer's image
  URL, also at a file's former path) is the reviewer's and answers the hold.
  - By default Full Auto keeps a file's current cover when the best cover for a single, EP or
    pre-1970 release is a store graphic (`full_auto_store_graphic_cover` = `keep_current`;
    `never_embed`, `embed`, `hold`, `hold_cover`); a file without a cover gets it; reported per
    item (`artwork_store_graphic`) and per batch (`store_graphic_cover_counts`).
  - `hold` holds the whole track with nothing written (`store_graphic_cover_held`, attention, kept
    for Review, `proposed.not_written`, artwork retry list), decided before Full Auto's own
    approval by one per-track discovery reused by the cover step; `hold_cover` writes the tags and
    holds only the cover (`cover_held`).
  - A hold makes no automatic approval (`approval` `not_made`) and never removes an existing one
    (`approval` `kept`); a current cover a reviewer wrote is kept whatever the setting except
    `embed` (`kept_reviewed`).
  - An album change that keeps the previous album's cover because of the setting reports
    `artwork_stale` (`full_auto_store_graphic_album_change` = `flag`; `report`), needs attention
    and joins the retry list; a reviewer's cover is never flagged.
  - The gate concerns only routes whose cover step would embed a cover.
- **Reviewer album search** (`manual-values` candidate without release or album group). Every
  discovery path searches the album by album artist (else artist), album and year: the MusicBrainz
  group (album plus artist, then the main title; same act or alias; Album before single; nearest
  year; none more than 2 years later; 5 then 25 results, at most 2 groups, typographic quotes
  searched as ASCII), Cover Art Archive fronts of first-year-or-next official editions (tier 0),
  Apple (US, then GB) and Deezer album search without song fallback, then the group's representative
  and Discogs album masters (`discogs_search_enabled` and a token), plus linked Discogs releases
  when fewer than three covers exist. A title naming the album only by its main title ranks after a
  full match, and a single's covers yield to an album master of the title.
- **Discovery reports.** `artwork.discover` names `perceptual_hash`, `preview_sha256` and the
  full-size `pin_target`; it reports `status` (`incomplete`) and `sources_not_searched`;
  `artwork_discover_cooldown` = `report`. `artwork.discover_many` takes up to 128 (path, candidate)
  pairs in four lanes with per-item errors; remembered discoveries are reused for 60 minutes for the
  same candidate and unchanged file (at most 256 and 48 MB with previews, one hour). Discovery
  decodes only a preview rendition per candidate; the original is fetched when the cover is picked;
  a Cover Art Archive original that answers HTTP 5xx, is gone (404, 410), is refused or
  rate-limited (403, 429; 0.8.37) or does not decode falls back to the same image's largest (1200
  px) thumbnail, keeping the requested original URL in provenance.
- **Desktop discovery.** One graphical stage/provider timeline with elapsed time and candidate
  count; safe previews stream into an image-only gallery and reorder best to worst; the candidate
  shown as Proposed cover art has an indigo selection, outlined once approved. Interactive discovery is
  cancellable with a 90-second ceiling; alternate renditions are tried concurrently within the
  worker and byte bounds; blank or dimensionless candidates are omitted. A changed album proposal or
  an artwork-empty source starts bounded discovery automatically and selects the best verified
  front; a same-row refresh keeps the search, while selection change, deadline, Apply handoff,
  closing and Cancel are reported as distinct outcomes; a request that ignores cancellation is
  detached from the retiring worker. Multi-selection suppresses automatic single-track artwork work.

</details>

<details>
<summary>Embedding, reviewer covers, cover-only writes and retries</summary>

- **Embedding.**
  - Bounded candidate ranking with provenance; the validated original is downloaded automatically
    for Embed (decoded type, signature, size and dimension checks; at most 25 MB; 16,384 px and 40
    MP); large opaque PNG covers are embedded as quality-92 JPEG.
  - Confirmed embedding resolves a bounded exact album cohort (album plus album artist, from
    current tags and each track's current proposal, with a source-current fallback) and applies
    the same approved bytes to accessible siblings with one verified backup, authorization,
    transaction, projection, History entry and Undo identity per file; the selected source commits
    first, then siblings in a bounded four-worker lane; the desktop asks a Yes/No cohort
    confirmation naming artist, album, count and scope, and declining keeps the primary-only write.
  - Execute consumes the exact byte-bounded single-use preview plan after revalidating every source
    identity; partial cohort writes report `failed_paths`, `artwork_retry_paths`,
    `artwork_retry_required_count`; deferred retry paths are rebound after metadata or filename
    transactions. Cohort paths are mapped back to the inventory's drive spelling before the
    follow-up Plex sync.
  - `artwork.embed` execute refuses a confirmation prepared for another scope; the desktop embed
    uses the cohort scope.
  - Artwork-only confirmation is durable and independent of metadata approval; when present, the
    reviewed metadata Apply includes it and applies both transactions in sequence.
  - `embed_artwork` off also stops desktop Apply and Approve & Apply from embedding a selected
    cover.
- **Full Auto artwork.**
  - Automatic artwork is single-source scoped: each preview is bound to the individually reviewed
    source before identities, capacity or confirmation; sibling proposals and identical payload
    bytes grant no sibling authority.
  - Full Auto embeds discovered artwork only when the approval took the candidate's album; a kept
    album gets no discovered cover; it never embeds folder, sibling or Plex covers unattended
    (`no_safe_candidate`).
  - `artwork_choices` (`{provider_key, image_id}`, `{keep_current: true}`,
    `{image_path, sha256?}` or `{image_url, provider_key?, sha256?}`) are bound into the
    confirmation and embedded only if still offered; `allow_web_artwork_in_full_auto` (off) allows
    a Brave web cover chosen in review.
  - Exact Apple collection binding for `itunes-collection-<id>` releases: collection id, artist,
    edition and provider URL must match, with no fallback to other catalogs, Cover Art Archive,
    release groups or Plex/folder art (nullable `collection_binding`; positive cache hits
    revalidated, negatives expire after six hours); the binding is checked before full bytes are
    fetched and again inside the final authorization transaction.
  - An explicit reviewer cover (`image_path`, `image_url` or any `artwork_choices` entry) is
    exempt from a verified Apple collection's own-cover rule; discovery picks for such a candidate
    keep it.
- **Reviewed covers in Full Auto.**
  - A reviewed cover (not `keep_current`) replaces the cover of a kept album too
    (`artwork_choice_replaced_current`); without a choice a kept album's cover is never replaced;
    a preserved release keeps every release field including the cover; a track with a reviewed
    cover never takes the trusted-local Plex fast path; `proposed.artwork` is labeled "Reviewed
    cover".
  - A reviewed cover that is not embedded is never silent: `artwork_choice_not_applied` with
    `_reason` (`release_preserved`, `reviewed_choice_unavailable`, `reviewed_image_mismatch`,
    `provider_not_allowed`, `provider_error`, `track_held`, `track_failed`), `_message`,
    attention, an event and counts.
  - Full Auto takes a reviewed cover from, in order: the reviewed-cover store first
    (`full_auto_reviewed_cover_resolution` = `store_first`; the plan stores the larger rendition
    once per picture), a remembered discovery, `pre_review_discovery`, `album_sibling_discovery`
    (same batch and album), `remembered_discovery`, a fresh discovery, `reviewed_url`; a refusal
    names every check (`artwork_choice_checks`).
  - Offer evidence records the covers each discovery offered (no previews) with the candidate's
    album for 12 hours (at most 2,048 discoveries, about 16 MB).
  - A held track's explicit reviewed cover is embedded alone through `artwork.embed` scope exact
    before a hold is settled (`full_auto_reviewed_cover_on_held_tracks`, on;
    `artwork_embedded_on_hold`; exclusions `track_held_excluded` / `artwork_on_hold_exclusion`:
    `source_recovery_required`, `write_refused`, `recovery_capacity_required`,
    `release_preserved`, a cover unavailable for an album change, a file unavailable or changed,
    no current candidate, `keep_current`); Plex then receives only the cover.
  - A cohort member's failed cover write still writes the album and reports `artwork_stale`.
- **Reviewer images** (`providers/reviewer_artwork.py`). `image_path`: a local or UNC JPEG/PNG
  regular file (no link or reparse point), at most 25 MB, size and mtime unchanged while read,
  validated by `validate_artwork_bytes` (signature, full decode, 16,384 px and 40 MP), identity
  SHA-256, provider `reviewer_file`. `image_url`: HTTPS on the Cover Art Archive, Apple, Deezer or
  Discogs image hosts (`REVIEWER_URL_PROVIDERS`), fetched by that provider's client with allow-list,
  redirect checks, rate limit, 25 MB and decode. `artwork.embed` takes them instead of
  `provider_key` plus `image_id` (optional `sha256`, `provider_key`); the preview reports
  `reviewer_image`; execution refuses a file whose SHA-256 changed
  (`_require_reviewer_artwork_unchanged`), also in Full Auto, desktop Embed and bundled Apply; a
  missing or changed file is `reviewed_choice_unavailable` (the album change is still written, the
  path joins the retry list). Review's artwork panel offers Choose Image File… and Use Image URL…;
  the image joins the gallery after discovered covers.
- **Reviewed covers that do not fail.**
  - A Cover Art Archive pin derives its sibling renditions (250, 500, 1200 and the original; a
    failed one is never retried); `perceptual_hash` (16 hex digits) appears on `artwork_choices`
    and `artwork.embed.preview`; embeds report `reviewed_cover_match` (`exact`, `held_preview`,
    `reviewed_cover_store`, `viewed_perceptual_hash`).
  - Re-encoded pins are accepted by perceptual match (`reviewed_cover_reencoded_pin` =
    `perceptual_match`), other Cover Art Archive renditions are tried on failure
    (`reviewed_cover_caa_rendition_fallback` = `other_renditions`), undecodable large originals
    fall back to the pinned rendition (`reviewed_cover_caa_large_original` = `pinned_rendition`),
    and each retry checks the written cover (`cover_retry_verification` = `perceptual_check`).
  - On a reviewed-SHA mismatch the image is evicted from the memory cache and downloaded once more
    uncached (`reviewed_image_refetched`); a failing Cover Art Archive original tries its
    1200/500/250 px thumbnails, the pinned one first; a reviewed cover byte-identical to the
    embedded front is not rewritten (`artwork_choice_already_embedded`).
  - A Discogs thumbnail pin takes its full image when a discovery offered it; the same signed URL
    is fetched with a reviewer's Accept header and matched within 8 bits
    (`reviewed_cover_discogs_same_url`, on).
  - A pin with `image_id` null is a URL pin in `artwork_choices`, tranche covers and
    `artwork.cover_only`.
- **Reviewed-cover store** (`full_auto_reviewed_cover_store`, on). Full Auto previews with
  `artwork_choices`, writes and embed previews keep accepted bytes in a bounded content-addressed
  store (`reviewed-covers`, 2 GB, oldest evicted first, reads re-verified by SHA-256); a stored pin
  is answered from it and a failed or different download falls back to it
  (`reviewed_cover_from_store`). Its index holds fingerprints and is kept parsed in memory; held
  previews are hashed once.
- **Cover size.** Reviewed-cover writers take the largest rendition of the same image (perceptual
  hash); `reviewed_cover_below_minimum` = `allow_when_no_larger` embeds a smaller cover only when
  nothing larger was offered (`cover_below_preferred_size`), else refuses naming the larger covers;
  `reviewed_cover_min_pixels` (300) refuses thumbnails (`reviewed_cover_too_small`); a kept row's
  cover is replaced only when wrong or missing (`reviewed_cover_replace_on` = `wrong_or_missing`).
  `cover_marker` marks representative covers and covers embedded under the preferred size in every
  journal event so `artwork.cover_upgrades.*` can search their albums again.
- **Self-titled albums.** A reviewed Discogs cover must be of the album's year (one year's
  tolerance, or the decided release's own year), read from the cached Discogs release or master,
  else it is refused at write time (`self_titled_edition`, `year_mismatch`).
- **Cover-only writes.** A reviewer image file or URL, a reviewed-cover store SHA-256 or a
  discovered image, with every artwork check, backup, verification, journal and `artwork.undo`;
  tags and names never change.
  - Scope `exact` (default) or `cohort` (the files whose tags name the album; never a reviewer
    album the tags do not name yet, a compilation-like title or a catalog number). Plans of
    `artwork.cover_only` and `artwork.embed` never interchange.
  - Full Auto writes a held or kept track's reviewed cover without a Review candidate through the
    cover-only write, as do retries (`full_auto_cover_only_without_candidate`, on; a kept track's
    outcome stays `reviewer_kept`).
  - Values discovery: `artwork.discover` and `artwork.discover_many` accept `reviewer_values`
    (album, album artist, artist, title, date) instead of `candidate_id`, and the covers are
    remembered for the file (`reviewer-values:` context, 12 hours; a choice's URL and SHA-256
    still resolve after a restart) so `artwork_choices` (`artwork_choice_source`
    `values_discovery`) and the cover-only write find them.
  - Desktop **Write a cover** previews the selected and embedded sizes, affected tracks and any
    new album images. It keeps identical and larger front covers by default. **Replace anyway**
    prepares a new preview for the larger covers. An incomplete final MP3 frame shown in the
    preview shares the cover write's backup and Undo.
- **Cover retries** (`full_auto_reviewed_cover_retry`, on). When a reviewed cover cannot be fetched
  or matched, Full Auto writes the approved album and tags and lists the cover
  (`cover_retry_pending`) in the `app_settings` document `reviewed-cover-retries-v1`; a retry runs
  `artwork.embed` scope exact. With the setting off, the album change is deferred instead. Stale
  covers are reported (`artwork_stale`, `artwork_stale_reason`, `artwork_stale_count`) and queued
  for retry, never removed automatically.
- **Representative covers** (`artwork.discover_representative`; Write a cover > Find a
  Representative Image). Kinds `artist_album` (the act's own album nearest in time from Deezer,
  MusicBrainz and Cover Art Archive), `artist_photo` (Wikidata P18 through MusicBrainz, Deezer,
  Discogs) and `keyword_image` (free-licensed Wikimedia Commons theme images), then a generated text
  cover (`representative_cover_kinds`, `representative_cover_generated` on,
  `representative_cover_license` = `free`). Candidates are `representative: true`, never the
  original front, and are embedded only through a reviewed pin unless
  `full_auto_representative_covers` = `automatic_when_none` (default `pins_only`). Tie-ins and
  pictures of another person are avoided first (`representative_cover_tie_in` = `avoid_tie_in`);
  `representative_cover_keyword_overrides`; same-name acts are disambiguated
  (`representative_cover_same_name_acts` = `disambiguate`); the operation accepts `keywords` and
  `content_class`.
- **Generated covers.** Deterministic Pillow PNGs addressed by `mp3gen:text-cover/v1/...`; installed
  fonts supply letters the bundled font lacks; reviewer texts win (`generated_text`,
  `representative_generated_cover_text`).
- **Folder art.**
  - The audit lists folder images Plex or Windows Media Player show as album art, classified
    single- or mixed-album (titles fold case, punctuation, bracketed qualifiers and trailing disc
    numbers; one title by several album artists is one album; folding errs toward keeping an
    image). Configured intake folders, per-call `excluded_roots` and their subfolders stay put.
    With an empty Intake folders list, no folder is held back.
  - Quarantine (all selected folders in one batch) moves images of mixed-album folders to
    verified managed recovery (`<backup>/folder-art-recovery/...`, SHA-256 receipts) on a share or
    to the Recycle Bin locally, recording attributes, one journaled operation per folder;
    `library.folder_art.restore` restores exact bytes and attributes, refusing an occupied name.
  - After a Full Auto batch moves a folder's tracks off a compilation no track still names, folder
    images showing no album of the folder go to managed recovery
    (`full_auto_quarantine_compilation_folder_art`, on; bound by every preview;
    `folder_art_quarantine`, event `folder_art_quarantined`), judged by the written tracks' former
    album and the embedded covers of at most 64 tracks; images an album still embeds stay; without
    a recovery folder nothing moves.
  - The separate `plex.folder_art.repair.preview` / `.execute` give each Plex album with tracks in
    the folders the cover its tracks consistently embed (perceptual hash within 8 bits, largest
    uploaded through the poster route, verified by content) or a refresh verified to no longer
    show the folder image (outcomes include `still_folder_art`, `needs_cover`). It is separate
    because the quarantine is a file-system operation that must work while Plex is down, Plex
    writes need their own confirmation, and the repair can run again later (after a Plex scan, or
    for folders quarantined earlier).
  - `plex.compare` reports `artwork_content_status` `folder_art_override` (with `needs_cover`);
    Full Auto and Plex Sync report `folder_art_attention`.

</details>

<details>
<summary><strong>Cover facts</strong></summary>

- Per inventory record, what its file's embedded picture is (`cover_facts`, migration
  `0083_cover_facts`): width and height from the image header, bytes, type, SHA-256 and the 64-bit
  difference hash, current while the file's size and modification time match.
- *Read cover facts* (Tools > Tags and names; `library.cover_facts.read`, `.start`, `.status`,
  `.cancel`): the tag picture of every Library track without current facts, never the audio,
  `cover_facts_read_workers` at once, stoppable and pausable between files, waiting while a media
  write runs; one Activity outcome per read. Scans record the facts of the MP3s they inspect
  (`cover_facts_at_scan`).
- The Albums view's contract (`application/cover_facts.py`: `cover_facts_coverage`,
  `summarize_album_covers`) and `library.cover_facts.summary`: each album's mixed covers (same
  SHA-256 or dHashes within 8 bits are one picture) and its majority picture's short side; every
  album of a library of about 150,000 tracks in about 0.36 s warm, reading the facts alone (a row
  counts only while current: the insert checks the record's identity, and a trigger marks the row
  stale (`stale_at`) when the file's size or modification time changes).

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [The write path and recovery](the-write-path-and-recovery.md) · Next: [Duplicates](duplicates.md)
