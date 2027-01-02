# Artwork

## Cover choice

The read-only operation `artwork.album_covers` takes the exact `key` returned by
`library.albums.list`. Use `POST /v1/artwork/album-covers`, MCP `artwork_album_covers` or
`beatneat automation call artwork.album_covers --input-file album.json` with
`{"key":"artist\u001falbum"}`. Current facts group the renditions. Each group gives a
source path and digest for its largest copy. Each song retains its exact size and active
review flags. Check `complete` and `without_picture` before reporting missing covers.

`ui.cover_chooser.CoverChooser` takes a service factory and a snapshot of the settings.
Call `load_album(key)` on the desktop or pass `set_album(document, previews)` with
previews keyed by digest. Connect `activity` to the activity line, `changed` to refresh
the host's preview, `settings_changed` to save changed preferences and `all_settings`
to open Settings. Read `choice` and `target_paths()` together. Revalidate decisions
and exact bytes before any preview. An online thumbnail is only a preview.
The chooser has no authority to record decisions or write files. The two pixel settings
control different things. `albums_small_cover_min_pixels` labels small covers and
`reviewed_cover_min_pixels` sets the preferred minimum for writing.

The portable v118 fields `artwork_selection` and `artwork_replacement` belong to Writing
covers. They do not grant embedding, network access or permission to change a locked field.
The original ranked mode remains the default. High confidence requires both the existing
strong evidence thresholds and the canonical original release check. The automatic
preview binds the source, current proposal, exact front, embedded digest and reason.
`automation/cover_selection.py` rejects ambiguous fronts and checks structure and colour
before a resolution upgrade. The release is checked again when the write is authorized.
High confidence requires the current recording's proposal. To replace a weaker choice,
the embedded picture must match the latest committed cover write for that proposal
that still stands after Undo. A snapshot at the same path cannot establish this.
An unverified cover is left for Review. A manual selection may also be a previously saved
choice.

`ArtworkProvenance` carries `release_id` and `selection_reason` through the artwork snapshot
or combined MP3 manifest. A local selection uses the immutable review context when no
catalog release is available. Keep the original serialization of old records that lack
both fields so Undo still matches their exact authorization. The Activity details query
reads these fields and the embedded digest only for the requested operations.

## Artist images

`artwork.artist_images.discover` resolves the scanned track's single album artist MBID directly
in MusicBrainz. Fanart.tv and TheAudioDB must echo the same ID and supply a portrait URL in their
artist image path. Commons uses the exact artist's unique Wikidata relation and its P18 file names.
Requests use the existing provider clients, with bounded JSON and validated image downloads.
The gallery selection ID binds the image URL, artist identity, source, licence and credit.

Preview records exact destination, existing image and new bytes. Folder publication uses the
reviewed sidecar transaction and verifies the entire folder's ownership. Plex publication verifies
the configured server, library, exact mapped track and artist, then saves the old poster before
uploading. Read-back proves the new selection and exact decoded pixels. Undo rechecks the current
selection and bytes, then proves the restored poster against the original digest. Activity and the
append-only artist image journal retain attribution. JPEG comments and PNG international text carry
the credit without changing pixels or removing the source's metadata.

The permission for an unstated reuse licence is machine-local and defaults on (since
0.8.55). With it on, such an image is previewed and saved like a licensed one; with it off, it is
discovery only. `personal_use_confirmed` is still accepted and recorded, but no longer required.
Explicitly restricted Commons files are discovery only. Plex's existing poster must
be recoverable before any upload. Pending Plex writes are visible in Activity for inspection.

Provider and format references are the [Fanart.tv API](https://api.fanart.tv/),
[TheAudioDB API](https://www.theaudiodb.com/free_music_api),
[TheAudioDB terms](https://www.theaudiodb.com/docs_terms_of_use.php),
[Plex local artist artwork](https://support.plex.tv/articles/215916117-adding-local-lyrics/),
and the [PNG specification](https://www.w3.org/TR/png/).

**[Developer reference](../developer-reference.md)** · Previous: [The write path](the-write-path.md) · Next: [Genres: junk genres, the genre rules and the genre repair](genres.md)

`application/artwork_service.py` discovers, ranks and validates covers from the catalogs, the Cover
Art Archive, Discogs, local folders and Plex; reviewed covers, representative covers and folder
artwork each have their own rules.

<details>
<summary><strong>Reviewer-supplied albums</strong></summary>

`ArtworkDiscoveryService.discover(..., reviewer_album=)` handles a candidate that holds
reviewer-supplied values (a `manual-values` candidate). It is passed by
`service._discover_candidate_artwork` (the one path for `artwork.discover`, the embed preview's
plan and Full Auto) and by the desktop's `CoverArtMetadataWorker`, which also passes
`album_artist`.

- When the album-group gateway has `search_album_release_groups` and `release_group_dated_releases`
  (MusicBrainz), `find_reviewer_album_editions` runs in the first source wave. A gateway without
  them keeps the MusicBrainz album match by artist and album title
  (`search_release_group_ids`).
- A catalog's `search_album` is called instead of `search`, and another act's albums are filtered
  by the another-act guard (`artwork_names_another_act`).
- Without a clean original front of an Album group, `_reviewer_album_fallbacks` asks the group's
  representative and `album_master_gateways` (`DiscogsMasterArtworkGateway`).
- `ArtworkRankingContext.original_release_ids` drives tier 0 and the other-design penalty in
  `_edition_penalties`.

</details>

<details>
<summary><strong>Another act's covers</strong></summary>

- Without release context, a cover whose provider names another act as the album's artist is
  marked `ArtworkCandidate.another_act`, ranks after the act's own front covers and is never
  recommended, so Full Auto does not embed it; a reviewer can still choose it. Only catalogs
  searched by album title can answer with another act's album.
- When fewer same-act images than `_MIN_STRUCTURED_ARTWORK_CHOICES` are found, the MusicBrainz
  album match looks for the act's own album group of that title; another act's cover does not
  count toward that minimum.
- With release context, `discover`'s `search_catalog` drops an Apple or Deezer image that
  `store_album_of_another_act` names: `artwork_names_another_act` and `tags_name_another_act` for
  every act of the candidate.

</details>

<details>
<summary><strong>Full-resolution fallbacks</strong></summary>

`fetch_full_resolution` routes a Cover Art Archive original that answers 404/410
(`_GONE_ORIGINAL_STATUSES`) or bytes that are no image (a `ProviderResponseError` other than a
size limit) to `_archive_thumbnail_instead`, like a 5xx answer.

`ProviderResponseSizeError` identifies a size refusal. This includes an empty artwork body,
a body over the byte limit and unsafe decoded dimensions (`ArtworkUnsafeDimensionsError`).
The fallback and the record of failed downloads use this type regardless of the message.

</details>

<details>
<summary><strong>The source's own embedded cover</strong></summary>

`ArtworkDiscoveryService.discover` drops a `plex` or `local` candidate whose fetched preview is the
source's own embedded front cover before it is offered, and records
`ArtworkSourceOutcome("<provider_name> own cover", "no_match", ...)`.

- `_embedded_cover_identity(source_path)` is read once per discovery through
  `read_media_embedded_front_cover`; `_EmbeddedCoverIdentity.matches` means the same SHA-256 or a
  dHash within `_OWN_COVER_MAX_DHASH_DISTANCE` = 8 (the Plex comparison's `same_image` bound).
- It runs only where previews are fetched: not for `load_previews=False`, not for the
  `library.process` count, and not for a contextual source without an image client.
- Full Auto is unaffected: `_full_auto_artwork_provider_allowed` never allows `plex`/`local`, so a
  recommendation becoming None only changes the warning text of `no_safe_candidate`.

</details>

<details>
<summary><strong>Contextual gateways and the album artist</strong></summary>

- The `ContextualArtworkGateway` protocol has `album_artist`, passed only to a gateway whose
  `search_context` takes it (`_accepts_keyword`, which generalizes `_supports_cancellation`).
- `PlexArtworkGateway.search_context` requires, with a candidate album, `_same_album` (equal
  `album_title_key(base_album_title(...))`; a Plex track without an album fails) and not
  `_another_act(track.album_artist, artist, album_artist)` (`tags_name_another_act` against each
  act).
- `LocalArtworkGateway` accepts and ignores it.

</details>

<details>
<summary><strong>Reviewed cover resolution and the offer cache</strong></summary>

- `discover_artwork` runs `_discover_and_remember_artwork`, which passes the candidate's
  `_ArtworkAlbumIdentity` (release group, release, album, act; `same_album`) to
  `_remember_artwork_discovery(album=...)`.
- That also records an `_ArtworkOfferEntry` (the discovery without previews or release listing via
  `_artwork_offer_snapshot`, the path, file size and mtime, and the time) in `_artwork_offer_cache`
  under the discovery cache lock (`_remember_artwork_offer_locked`): at most 12 h, 2,048 entries
  and an estimated 16 MB (`_artwork_offer_retained_bytes`), evicted oldest first. A call without
  `album` (an adopted cover) records nothing.
- `execute_full_auto` resolves an `artwork_choices` cover through
  `_resolve_reviewed_artwork(source, candidate_id, choice, batch_paths=absolute_paths)`, which
  returns a `_ReviewedArtworkResolution` (image document, `source`, `reviewed_sha256`,
  `sibling_path`, or `checks` and `refusal`). Sources, in order:
  1. the candidate's remembered discovery;
  2. the file's own offer entry (`pre_review_discovery`; `_CONTEXTUAL_ARTWORK` covers only while
     the file is unchanged);
  3. offer entries of other batch paths with the same album (`album_sibling_discovery`);
  4. earlier candidates of the unchanged file (`remembered_discovery`);
  5. a fresh `discover_artwork`;
  6. the reviewed URL (`reviewed_url`).
- Adopted covers go through `_adopt_artwork_candidate` into the candidate's remembered discovery,
  so `_preview_artwork_embed` / `_cached_artwork_discovery` and the plan checks need no separate
  path.
- A refusal sets the item's `artwork_choice_checks` (`_artwork_check` documents) and raises with
  `_reviewed_artwork_refusal(...)`.
- External clients can read `artwork_choice_checks` and `artwork_choice_source` instead of parsing
  warnings, and should still pass `image_url` and `sha256` with reviewed covers when they have
  them.

</details>

<details>
<summary><strong>Exact Apple collection artwork</strong></summary>

Independently proven original-album proposals use an exact Apple collection artwork lookup.

- The namespaced collection ID selects only the bounded exact lookup gateway, never Cover Art
  Archive or broad/contextual fallbacks.
- The response must match the collection ID, artist, album edition and a provider-owned URL.
- Positive cache hits are revalidated; negative entries expire after six hours and are
  cue-specific.
- An immutable collection/artist/album binding (`collection_binding`, an additive discovery result
  field) travels with discovery and is checked against the current Review candidate before
  full-byte fetching and the transaction preview/confirmation flow, and again inside the final
  authorization transaction, so a candidate changed after preview cannot reuse the old confirmed
  cover. Exact-path maintenance shares the final check.
- Legacy unbound cached results cannot authorize this lane. Missing or failed artwork stays an
  actionable retry. There is no group-write authority.

</details>

<details>
<summary><strong>Artwork retry paths after renames</strong></summary>

Artwork retry paths are rebound only after successful metadata/filename transactions and only for
the renamed source; failed or unrelated sibling paths keep theirs. Full Auto summary and item
consumers receive the current retry paths. Full Auto artwork is single-source scoped.

</details>

<details>
<summary><strong>Embedded picture MIME types</strong></summary>

`audio/id3_reader.py` maps "image/jpg" and "image/pjpeg" to "image/jpeg".

</details>

<details>
<summary><strong>Folder artwork rules</strong></summary>

`domain/folder_art.py` holds the pure rules: `folder_art_kind` (Plex poster and background names,
Windows Media Player `AlbumArtSmall.jpg` / `AlbumArt_{GUID}_Large|Small.jpg`), `album_title_key`,
`summarize_albums` and `classify_folder` (two or more album titles = mixed).
`application/intake_inbox.py` compares folder identities to the saved `intake_folders`
and explicit `excluded_roots`; an empty `intake_folders` holds no folder back (no folder name
is a rule). Scope-dependent
auditors and companion planners require an explicit keyword argument. Folder-art analysis
caches include intake membership. Quarantine rechecks the current protected scope before
opening a journal operation.

</details>

<details>
<summary><strong>Folder artwork audit, quarantine and journal</strong></summary>

`application/folder_art.py`:

- `FolderArtAuditService`: read-only directory listing, current inventory tags, tag fallback.
- `FolderArtQuarantine`: moves files into managed recovery with `duplicate_recycle`'s
  `_copy_verified` / `_stable_identity`, or to the Recycle Bin; restores with attributes.
- `FolderArtJournal`: folder operations in `duplicate_recovery_events` (kind `library_delete` /
  `duplicate_restore` with `details.artifact = "folder_art"`; see "The duplicate recovery
  journal" under [Database, migrations and retention](database.md)).

`automation/folder_art_operations.py` (`FolderArtOperations`) implements the six operations
(audit, quarantine preview and execute, restore, Plex repair preview and execute), the Plex repair
plan and its verification, `plex_overrides` for `plex.compare`, and `attention_for_paths` for the
Full Auto and Plex Sync notices. `AutomationService` keeps thin delegates (`audit_folder_art`,
`preview_folder_art_quarantine`, `execute_folder_art_quarantine`, `restore_folder_art`,
`preview_plex_folder_art_repair`, `execute_plex_folder_art_repair`).

The Folder artwork preview binds the recovery paths to the confirmation. A fresh random value and
the checked inputs determine the batch name. Each folder and chunk has its own operation ID.
Execution rebuilds the plan and checks the confirmation before starting the journal. Move and
Undo use the same path comparison. The results and Activity use the actual receipts.

The Tools page (0.9.9) shows the folders as a contact sheet:

- `ui/tool_adapters_folder_art.py` uses the calls above and the confirmed cover batch operation.
  One Apply takes the first chosen folders within 500 tracks. A stopped check keeps the folders it
  read ahead and goes on with the next one.
- `ui/folder_art_review.py` reads folder images and bounded embedded thumbnails on a worker, and
  sorts each folder into one lane (`waiting`, `clear`, `chosen` and so on).
- `ui/folder_art_sheet.py` is the sheet: a `QListView` over the page's own model, so ticks,
  selection and filters stay those of the page. A delegate paints the cards.
- `ui/folder_art_panel.py` shows the covers and decision keys in the drawer and keeps Move in the
  fixed action bar. `ui/cover_tiles.py` holds the cover tiles, shared with Write a cover.
- `ui/cover_pictures.py` decodes thumbnails off the window's thread and keeps the last ones used.
  A card paints without its picture until the picture is ready.

`application/folder_art.folder_finding` is the one rule for what a check can say of a folder. The
page asks it for each card, and `audit()` counts it for the Library check-up in `left_open`:

- `UNREAD_FINDINGS` are no answer. The page takes them off "n read" (`AuditOutcome.unread`).
- `not_repairable` is checked and not right, and nothing here can put it right (`unsolved`).
- `compare` needs the covers. Only the page reads them, so an audit alone never proves the
  all-clear.
- A folder that could not be listed keeps its card: `unread_folder` holds the reason.

Both cover tools write only what the person compared. At Apply, `changed_tracks` (Folder artwork) and
`WriteCoverTool._as_shown` read every chosen track's cover again. What changed, can't be read or lost
its Undo is left out with the reason. A server that doesn't answer stops the plan instead.

- Both report the rows they left out in `ApplyOutcome.left_out` and the ones the write never got to
  in `not_reached` (`cover_only_run.not_reached`). Only these keep their tick.
- `WriteCoverTool.proposal` is what a tick means: the audited track, with its cover's digest, and
  the digest of the new cover. Folder artwork drops the decision of every other folder of a write.
- The service keeps the pictures of its plans in 48 MB. `plans_let_go` counts them, also for a
  server that writes, and the write takes what still fits.
- A run cancelled or paused in Activity before it began answers without a result. `ended_early`
  says so.

The Plex box in Folder artwork and Write a cover starts clear in both sync modes. The desktop
passes the explicit choice to `execute_cover_only_batch(synchronize_plex=...)`. The run's
`plex_posters` says what Plex shows afterwards. The header, the question, the result and Undo name
the posters, because Undo does not change Plex.

After Apply, an action or an Undo, `recheck` of each tool reads only what the write touched:

- Folder artwork lists the written folders anew, with the sibling folders that got a copy and any
  folder a plan left out (`_stale`). Every other folder comes from memory with its decision.
- A decision holds the covers it was made for (`_Decision.seen`). Other covers drop it.
- A folder or track that could not be read again is `left_out`. It takes no decision and no tick
  before the next check. An Undo without that check drops the decision, too.

Sibling image copies use the existing companion creation journal. Revision
`0112_cover_companion_copies` adds one append-only authorization per exact destination
path and image digest. The copy is tied to the parent artwork operation while its destination
track supplies identity evidence only. Downgrade stops while a sibling image's latest receipt
needs recovery or can still be undone. Recover or undo the affected copies first. Aborted and
undone receipts remain in the companion journal after downgrade.

Tests: `tests/unit/domain/test_v0743_folder_art_rules.py`,
`tests/unit/application/test_v0743_folder_art.py`,
`tests/unit/automation/test_v0743_folder_art_operations.py` (fake Plex),
`tests/unit/automation/test_v0743_folder_art_interfaces.py`,
`tests/ui/test_v0846_folder_art_page.py`, `tests/ui/test_v099j_folder_artwork.py`,
`tests/unit/automation/test_v0846_folder_companion_copy.py`.

</details>

<details>
<summary><strong>Reviewer image sources</strong></summary>

`providers/reviewer_artwork.py` holds the reviewer's own cover sources:

- `ReviewerImageChoice` (`for_path`, `for_url`: kind, provider key, image id, URL, path,
  `expected_sha256`; `cover_image()` builds the `CoverArtImage` that a plan's only candidate
  carries).
- `ReviewerImageFile` (path, `file:` URL, size, mtime, SHA-256, the validated
  `ArtworkImageBytes`).
- `read_reviewer_image_file(path, expected_sha256=)` is the one reader: `lstat` (regular file, no
  link or reparse point, 1 byte to 25 MB), one bounded read with `fstat` and a second `stat` (size
  and mtime unchanged), JPEG/PNG by signature, then the provider path's `validate_artwork_bytes`. A
  SHA-256 other than `expected_sha256` raises `ReviewerArtworkChanged` (a `ReviewerArtworkError`,
  which is a `ValueError`).
- `reviewer_url_provider` accepts HTTPS only for `artwork_policy.REVIEWER_URL_PROVIDERS` (Cover Art
  Archive, Apple, Deezer, Discogs), each with its existing redirect policy.
- `ReviewerImageFileClient` reads a `reviewer_file` `file:` URL; it is registered in
  `create_artwork_discovery_service` and reached only through an explicit reviewer candidate (the
  desktop's full-resolution fetch).

`artwork_policy.provider_artwork_url_permitted("reviewer_file", url)` admits a `file:` URL of a
`.jpg`/`.jpeg`/`.png` name without credentials, query or fragment; the SQLite provenance UDF and
`ArtworkProvenance` use it, so the provenance check needs no schema change.

</details>

<details>
<summary><strong>Reviewer covers in the service</strong></summary>

- `preview_artwork_embed` / `execute_artwork_embed` take `image_path`, `image_url` and `sha256`
  beside `provider_key` / `image_id`; `_reviewer_artwork_choice` validates the combination
  (`_artwork_image_arguments` for `invoke`).
- `_build_artwork_plan(reviewer=)` builds the discovery from the reviewer's image alone
  (`_reviewer_artwork_payload`: a file is read there, without creating the provider service; a URL
  is fetched by the provider's image client).
- `_ArtworkPlan.reviewer` (`_ReviewerArtworkBinding`: choice, document, `file_sha256`) carries the
  `reviewer_image` that the preview reports and the plan id binds.
- `_take_confirmed_artwork_plan` matches an execute-time `sha256` (`_reviewer_plan_has_sha256`);
  `_require_reviewer_artwork_unchanged(plan)` runs at the top of `_execute_artwork_plan`.
- `written_twin._carried_cover` names a `reviewer_file` cover instead of carrying it.
- Full Auto's use is in "Reviewer images as cover choices" under [Full Auto, tranches, batches and
  operation runs](full-auto-and-runs.md); the desktop's in [Desktop
  UI](desktop-ui.md)
  "Reviewer artwork in the main window".

Tests: `tests/unit/providers/test_v0752_reviewer_artwork.py`,
`tests/unit/automation/test_v0752_reviewer_artwork.py`,
`tests/unit/automation/test_v0752_reviewer_artwork_formats.py`.

</details>

<details>
<summary><strong>Explicit choices and the Apple collection</strong></summary>

`_build_artwork_plan(explicit_choice=)` (passed by Full Auto for an `artwork_choices` entry; a
`reviewer` is always explicit) skips the check "Artwork selection differs from the verified Apple
collection" and binds the plan's discovery to the current `ArtworkCollectionBinding`, checked again
by `_require_current_artwork_collection_binding`.

</details>

<details>
<summary><strong>Stale renditions and Cover Art Archive fallbacks</strong></summary>

- `ArtworkImageMemoryCache.evict`, `ArtworkImageClient.fetch(use_cache=)` and
  `ArtworkDiscoveryService.fetch_full_resolution(use_cache=, expected_sha256=)`; `_fetch_image`
  passes `use_cache` only to a client that takes it, and the service's `_full_resolution` does the
  same for the processor.
- `_build_artwork_plan` retries once uncached on `_ReviewedArtworkMismatch`
  (`_ArtworkPlan.reviewed_image_refetched`, preview field `reviewed_image_refetched`).
- Cover Art Archive: `_archive_original_unavailable` (5xx, 404/410, a network failure) and
  `_reviewed_archive_thumbnail` (every rendition, the pinned SHA-256 first); the reviewed-URL
  adoption in `_resolve_reviewed_artwork` sets `cover_art_archive_thumbnail_urls`.

</details>

<details>
<summary><strong>Large Cover Art Archive originals</strong></summary>

`artwork_service.fetch_full_resolution(pinned_rendition_fallback=)`: an original too large or
unsafe to decode falls back to `_reviewed_archive_thumbnail`, the rendition whose SHA-256 is the
pin; the report makes `FailedRenditions` (`automation/reviewed_cover_evidence.py`) remember the
failed original, so later rows ask for the renditions first and the larger-rendition step does not
download it again. `representative_cover_operations.larger_rendition` skips and records an address
too large to decode (`TOO_LARGE_RENDITION`, `"larger than the image size limit"`).

Setting `reviewed_cover_caa_large_original`: `pinned_rendition` (default; the original is still
asked for first) or `drop` (an original too large to decode is replaced by the discovery's preview
when it holds one, else the candidate is dropped).

</details>

<details>
<summary><strong>Cover retry verification</strong></summary>

`service._verify_retried_cover(source, choice)` runs after a cover retry. Setting
`cover_retry_verification`: `perceptual_check` (default) compares each retried file's embedded
front with its pin (its SHA-256, else the pinned picture's perceptual hash) and keeps a retry whose
front is another picture pending and reported; `off` skips the check.

</details>

<details>
<summary><strong>Linked Discogs releases</strong></summary>

`ArtworkDiscoveryService(include_linked_discogs=)` (from `artwork_include_linked_discogs` in
`create_artwork_discovery_service`) and `discover(include_linked_discogs=)`; `discover_artwork`,
`discover_artwork_many` and `_discover_candidate_artwork` pass it only when named;
`ArtworkRequest.include_linked_discogs` and MCP `artwork_discover` take it. The desktop control is
`artwork_linked_discogs_setting` (main window, Artwork tab). Tests:
`tests/unit/application/test_v0765_linked_discogs_artwork.py`.

</details>

<details>
<summary><strong>Cover-only writes</strong></summary>

- `preview_cover_only` / `execute_cover_only` (operations `artwork.cover_only.*`) write a cover to a
  file without an identification candidate.
- `_cover_only_choice` normalizes the cover (reviewer image, store pin, discovered image).
  `_resolve_cover_only` returns a `_CoverOnlySelection`, trying in order: the reviewer image, the
  reviewed-cover store's `source_url` for a pin, remembered discoveries and offers of the
  unchanged file (the reviewer values' context first), batch siblings of the same album, a fresh
  values discovery, the reviewed URL; else a `refusal`.
- `_preview_cover_only_selection` builds the plan with `_build_artwork_plan(cover_only=
  _CoverOnlyContext)`: `candidate_id` is then the cover context (`_cover_only_context_id`:
  `cover-only:` and a digest of the cover), with no `_artwork_candidate_context`, no collection
  binding, and the cohort from `_cover_only_cohort`
  (`AlbumArtworkCohortService.resolve(include_review_proposals=False)`).
- `_ArtworkPlan.cover_only`; `plan_document["cover_only"]` appears only then (other plan ids are
  unchanged); `_take_confirmed_artwork_plan` refuses a cover-only plan; the preview document is
  `_artwork_plan_preview` (shared with `_preview_artwork_embed`). The artwork authorization row
  takes the context as its candidate id (an opaque string).
- Before issuing confirmation, both previews compare every planned source's size and
  modification time with the Library. Scan changed files first. Projection of a receipt
  whose input differs from the inventory uses the scan transition for unproven audio.
  The previous fingerprint is comparison evidence only. The proposal reopens and the
  current run determines whether Applied and a manual filename choice still count.
- Full Auto: `_full_auto_embed_reviewed_cover_on_hold(allow_cover_only=)` resolves and writes
  through it when the file has no candidate (Full Auto passes the bound
  `full_auto_cover_only_without_candidate`; `execute_cover_retries` the value it binds).
- Tests: `tests/unit/automation/test_v0770_cover_only_writes.py`,
  `tests/unit/automation/test_v0770_cover_interfaces.py`.

</details>

<details>
<summary><strong>Values discovery</strong></summary>

- `_ReviewerValues` (its context id comes from the values), `_parse_reviewer_values`,
  `discover_artwork(candidate_id=None, reviewer_values=)` and `_discover_reviewer_values`
  (`processor.discover(None, reviewer_album=True, ...)`, remembered under
  `_ReviewerValues.album_identity`) discover covers from a reviewer's values instead of a
  candidate. `discover_artwork_many` items are `(path, None, values)`; `_resolve_reviewed_artwork`
  step 3 reports `values_discovery`.
- Presentation-only service methods (not dispatched, no catalog entry):
  `remembered_artwork_discovery(path, context_id)` and `held_artwork_plan_image(confirmation_id)`.

</details>

<details>
<summary><strong>Discogs covers for singles</strong></summary>

- Release kind: `domain/artwork_edition.single_release_kind`. `ArtworkDiscoveryService(
  linked_discogs_for_singles=, single_release_gateways=)`, `discover(release_types=,
  release_country=)`, `ArtworkDiscovery.linked_discogs_reason`, `ArtworkCandidate.non_original`,
  `mark_store_graphics`, `ArtworkRankingContext.release_types` (`pre_lp_single` takes EPs and never
  an Album group). `discover` passes `country` and `kind` only to a gateway that takes them
  (`_accepts_keyword`).
- `AutomationService._discover_candidate_artwork(release_types=, release_country=)`:
  `_candidate_release_types` and `_candidate_release_country` (the candidate's stored MusicBrainz
  release entry). Wiring in `application/provider_runtime.py`.
- `providers/discogs.DiscogsSingleArtworkGateway.search_single(country=, kind=)` runs
  `_single_search_plan`: Shellac + year up to `SHELLAC_LAST_YEAR` (1959), Single + year,
  unfiltered, Shellac; for an EP: EP + year, unfiltered. Each query is cached on its own
  (`_single_search_cache_key`, prefix `single-release-search:v2:`; rows carry the country); the
  search stops at `_has_original_single`, and `_ranked_singles` orders what `_single_row_kept`
  keeps. `discogs_searched_image`, `SINGLE_SEARCH_IMAGE_SUFFIX` (98; masters 99).
- `DiscogsSingleSearchPolicy` (requests, eps, offer_reissues, offer_undated, year_window,
  countries) is built by `application/provider_runtime.discogs_single_search_policy` from
  `artwork_discogs_single_requests` (default 3, 1-6), `artwork_discogs_single_eps`
  (`after_singles` (default), `with_singles`, `never`), `artwork_discogs_single_offer_reissues`
  (off), `artwork_discogs_single_offer_undated` (on), `artwork_discogs_single_year_window`
  (default 2) and `artwork_discogs_single_countries` (default `"US, UK"`). The switches
  `artwork_linked_discogs_for_singles` and `artwork_discogs_single_search` (both default on) turn
  the linked releases and the search on.
- Title variants: `domain/album_title.song_title_keys`, `song_titles_match`, `song_search_title`;
  `_song_title_rank` (whole title, A side, other side; "X = Y").
- Desktop: `ui/cover_followup_settings.ArtworkSinglesSettingsGroup`,
  `ui/logic_settings.DiscogsSingleSearchSettingsGroup`.
- Tests: `tests/unit/application/test_v0770_singles_artwork.py`,
  `tests/unit/providers/test_v0770_discogs_single_search.py`,
  `tests/unit/providers/test_v0771_discogs_single_search.py` (recorded pages in
  `tests/unit/providers/data/discogs_single_search_20261016.json`).

</details>

<details>
<summary><strong>Compilation sleeves in folder art</strong></summary>

- `domain/folder_art.is_compilation_album`, `compilations_left`;
  `FolderArtQuarantine.quarantine(managed_recovery=)`, `FolderArtJournal.quarantine_started(
  origin=)`; `FolderArtOperations.quarantine_compilation_sleeves` (with
  `_embedded_cover_fingerprints`).
- `AutomationService._full_auto_quarantine_compilation_sleeves` is called in
  `_execute_full_auto_in_scope` after the post-apply Plex sync and before the delayed rechecks
  (bound `full_auto_quarantine_compilation_folder_art`, default on; the preview's
  `backup_directory`), moving a compilation album's folder sleeve to managed recovery.
- Desktop `ui/cover_followup_settings.FullAutoCoverSettingsGroup`. Tests:
  `tests/unit/automation/test_v0770_folder_art_sleeves.py`.

</details>

<details>
<summary><strong>Settings that gate artwork</strong></summary>

- Embedding: in `ui/main_window.py` `_present_file_apply_confirmation`, the `BundledArtworkApply`
  needs `embed_artwork`; `cover_not_embedded` puts the not-embedded line in the confirmation's
  unchanged list; `_approve_selected_candidates` skips the bundle fetch and says so. The service's
  `_build_artwork_plan` refusal names Settings > Covers and art > Writing covers.
- When a bundled cover succeeds, `ArtworkApplyController` removes its Apply from the queued
  startup results and ignores that same Apply in a startup read still in progress. A later Apply
  of the song has a different operation ID and keeps its place.
- MusicBrainz off: `application/provider_runtime.create_artwork_discovery_service` leaves
  `release_group_gateway` None, `linked_release_gateways` empty and Fanart.tv out when
  `musicbrainz_enabled` is off.
- Tests: `tests/unit/automation/test_v0771d_settings_govern.py`,
  `tests/ui/test_v0771d_settings_govern.py`.

</details>

<details>
<summary><strong>Show posters</strong></summary>

Representative discovery derives the show from the artist and a full date-and-venue album title.
`application/show_poster_evidence.py` checks Commons' file title or description for a poster term,
the full act and venue names and the complete date. Another full date or an act identified in
another listing makes the record ambiguous. The module validates the licence and attribution.
The Commons gateway has a separate
cache key for responses that include the description. The manual search ranks a verified poster
before the nearest album cover and then uses the remaining enabled cover kinds in their usual
order. The automatic representative candidate path omits poster discovery.

The cover-only preview treats a poster as evidence bound to the discovered file's identity. It
uses the same retained image bytes and the licence link, source and attribution from that
discovery. Preview refuses the write if the artwork preparation would change those bytes. The usual
write plan holds its embedded image, the source identity, any companion output, the backup and
confirmation. All writes and restores use the existing artwork transaction and its Undo.

</details>

<details>
<summary><strong>Representative covers: keywords and marks</strong></summary>

- `domain/cover_keywords.py`: `clean_cover_text` (drops disc, track and volume numbers, dates,
  years, URLs, featured credits and version notes in brackets), `significant_words`,
  `cover_keywords` (theme table `_THEMES`, gazetteer `_PLACES`, phrases of two words or more
  without acronyms), `themes_of`.
- `domain/representative_cover.py`: the kinds; the image type `("Representative", kind)` (never
  `front`); `representative_kind_of` (from the types, `generated`, `wikimedia`, or a Deezer
  `/images/artist/` URL); `cover_marker` (the journal mark: `representative`,
  `representative_kind`, `below_preferred_size`, `allow_small`).

</details>

<details>
<summary><strong>Representative-cover discovery and operations</strong></summary>

- `application/representative_artwork.py` `RepresentativeArtworkService.discover`: one thread per
  searched kind under a 55-second deadline; previews through the provider image clients; each
  picture once across kinds (by dHash); larger before smaller within a kind; collections only
  when the act has nothing else; related albums by `_Affinity`.
- `application/representative_runtime.build_representative_artwork_service` (shared limiters,
  breakers, coalescers, provider cache). `provider_runtime.representative_image_clients`
  registers `wikimedia` and `generated` in every artwork discovery service, so the embed path
  fetches through them.
- `artwork_policy` allows `wikimedia`, `generated` and the Deezer artist path;
  `REVIEWER_URL_PROVIDERS` and `ReviewerImageChoice` (`representative_kind`, `for_url` /
  `for_path`) take them; `ArtworkProviderKey` has both; `ArtworkProvenance` accepts the `mp3gen`
  scheme for `generated`. The providers are under [Providers and network](providers-and-network.md).
- Operations (`automation/representative_cover_operations.py`, delegates in `service.py`):
  - `artwork.discover_representative` (remembered under `representative:<digest>`);
  - `artwork.cover_upgrades.list` (`db/cover_marker_repository.marked_cover_commits`: per file the
    newest committed, not undone, not superseded marked write; `still_embedded` by the front
    cover's SHA-256) and `artwork.cover_upgrades.check` (the values discovery of
    `artwork.discover`). A file is the inventory record that held the journal's path when the
    write committed (`holders_at_write_time`: the record whose first
    `inventory_path_history` departure from the path came after the write, else the record at the
    path now), so `MarkedCoverCommit.source_path` is the file's current path (`journal_path`,
    `inventory_record_id`, `followed` say how it was found), a later cover write of the same file
    at any path supersedes the marked one, and a path another file took later never inherits the
    marker. One read each for the marked writes, the later writes and their undos, and chunked
    reads of the paths' holders, only for the paths the marked files held (a fixed handful of
    queries plus one per 500 paths);
  - `larger_rendition` (`application/cover_renditions.larger_renditions`,
    `ArtworkDiscoveryService.fetch_rendition`; the same dHash within 8 bits) and `size_decision`
    / `larger_alternatives` (setting `reviewed_cover_below_minimum`; alternatives from the
    file's remembered discoveries and offers).
- Interfaces: HTTP `POST /v1/artwork/discover-representative`,
  `POST /v1/artwork/cover-upgrades/list` and `/v1/artwork/cover-upgrades/check`; MCP
  `artwork_discover_representative`, `artwork_cover_upgrades_list`,
  `artwork_cover_upgrades_check`. `artwork_cover_only_preview` and its route take
  `representative_kind` and `allow_small`.
- Settings `representative_cover_kinds` (at most 3, default `DEFAULT_SEARCHED_KINDS`),
  `representative_cover_generated` (default true: a locally generated text cover of the album and
  artist is offered last), `representative_cover_license` (`free` default,
  `free_no_share_alike`, `public_domain`). Desktop rows `ui/representative_cover_settings.py`
  (Settings > Covers and art, below Cover editions); informationals
  `ui/setting_details/representative_covers.py`. Desktop action:
  `CoverSourcePicker.representative_button` / `write_cover_page._ChooseCover._search`
  (`{"representative": True, ...}`).
- Tests: `tests/unit/domain/test_v0786_cover_keywords.py`,
  `tests/unit/application/test_v0786_representative_artwork.py`,
  `tests/unit/automation/test_v0786_representative_covers.py`,
  `tests/unit/automation/test_v0786_representative_interfaces.py`,
  `tests/ui/test_v0786_representative_covers_ui.py`.

</details>

<details>
<summary><strong>Cover marks on writes and pins</strong></summary>

- `_build_artwork_plan` takes `allow_small`, runs the larger rendition and the size decision for
  reviewed covers (`reviewed_minimum` or a cover-only write), and computes
  `_ArtworkPlan.cover_marker` (part of the plan id only when present) and
  `larger_rendition_url`.
- `ArtworkMutationExecutor.apply(cover_marker=...)` puts `cover_marker` in every event payload
  only when present; the execution snapshot and Undo validation compare the other keys.
- Previews, writes and Full Auto items report `cover_marker`, `representative`,
  `representative_kind`, `cover_below_preferred_size` and `larger_rendition_url`
  (`_cover_marker_report`, `_cover_mark_fields`).
- Pins: `_pin_marks` (`representative_kind`, `allow_small`) in `_cover_only_choice` and
  `_normalized_full_auto_artwork_choices` (cover decisions and tranche pins go through it);
  `_reviewed_pin_types` types an adopted reviewed URL; `_reviewed_url_form_allowed` lets a
  `generated` pin name its `mp3gen:` address.

</details>

<details>
<summary><strong>Representative covers in Full Auto</strong></summary>

- `full_auto_representative_covers` (`pins_only` default, `never`, `automatic_when_none`; in
  `_FULL_AUTO_COVER_RULE_DEFAULTS`, bound into the preview only when changed):
  - `never` refuses a representative pin (`provider_not_allowed`,
    `_REPRESENTATIVE_NOT_IN_FULL_AUTO`);
  - `automatic_when_none` adopts the first representative candidate when discovery recommended
    nothing (`_full_auto_automatic_representative`).
- A marked plan skips the single rewrite, so its artwork transaction carries the mark; held covers
  and cover retries follow the setting (`_held_cover_is_representative`).

</details>

<details>
<summary><strong>Reviewed-cover minimum size</strong></summary>

- `_ReviewedCoverTooSmall`, `_reviewed_cover_size_refusal`: checked in `_build_artwork_plan`
  after the bytes are verified and before the reviewed-cover store keeps them, when
  `reviewed_minimum` (Full Auto's `artwork_choices` and held-track covers, cover retries) or
  `cover_only`.
- Mapped to `reviewed_cover_too_small` in Full Auto's artwork step (no pending cover retry), in
  `_full_auto_embed_reviewed_cover_on_hold` and in the preview prefetch (`_store_reviewed_cover`).
- `reviewed_cover_min_pixels` (0-3000, default 300); `reviewed_cover_below_minimum`
  (`allow_when_no_larger` default, `refuse`, `always_allow`) decides a cover under the preferred
  minimum (`size_decision`).
- Desktop rows `ui/rereview_settings.py` (Library); informationals
  `ui/setting_details/rereview.py`.
- Tests: `tests/unit/automation/test_v0783_reviewed_cover_size.py`,
  `tests/unit/automation/test_v0786_cover_size_rule.py`.

</details>

<details>
<summary><strong>Discogs renditions and reviewed Discogs pins</strong></summary>

- `providers/discogs_images`: `discogs_thumbnail_url`, `discogs_image_key`,
  `discogs_signed_image_url`.
- Full-size covers (`reviewed_cover_discogs_full_size`, default true):
  `_discogs_full_size_candidate` searches the remembered discoveries and offers;
  `_discogs_full_size_reviewer_choice` rewrites a reviewer URL choice; `_resolve_reviewed_artwork`
  and `_resolve_cover_only` use it before the reviewed-URL step.
- `artwork.discover`'s `pin_target` and `preview_is_thumbnail` come from `_artwork_pin_target`,
  which always sets `perceptual_hash` and `perceptual_hash_of`; discovery facts add
  `preview_sha256` and `perceptual_hash`.
- Same URL (`reviewed_cover_discogs_same_url`, default true;
  `automation/service._discogs_same_url_match`): Discogs serves different bytes per Accept
  header, so a pin is matched by the same signed URL, then by
  `ArtworkService.fetch_accept_variants` over `DISCOGS_REVIEWER_ACCEPTS`
  (`ArtworkProvider.fetch(accept=)`; a non-default Accept bypasses the memory cache) to the exact
  reviewed bytes, then by the dHash distance within `_REVIEWED_ARTWORK_PIXEL_TOLERANCE`. It runs
  after the refetched verification and in `_store_reviewed_cover`.
- Desktop rows for both settings in `ui/rereview_settings.py`; informationals
  `ui/setting_details/rereview.py`.
- Test: `tests/unit/automation/test_v0785_discogs_reviewed_pins.py` (a fake Discogs serving other
  bytes per Accept header).

</details>

<details>
<summary><strong>A candidate's Discogs sources and the A-side search</strong></summary>

- `application/artwork_service.py`: `ArtworkDiscoveryService(candidate_discogs_sources=,
  a_side_album=)`, `discover(..., candidate_discogs=)`. `candidate_extra` (not in reviewer mode)
  asks linked releases (`linked_for_candidate`, reason `candidate_discogs`), runs the single
  search also for `pre_1970` and for an "A / B" title (`domain/artwork_edition.a_side_title`: a
  spaced slash only) over `single_titles` (the song, then the A-side), and runs
  `_candidate_album_masters` (also used by `_reviewer_album_fallbacks`, which passes `a_side`).
- `create_artwork_discovery_service` sets the service default from
  `artwork_candidate_discogs_sources == "always"`;
  `AutomationService._discover_and_remember_artwork` and the desktop's `CoverArtMetadataWorker`
  pass `candidate_discogs` unless the setting is `never`
  (`_discover_candidate_artwork(candidate_discogs=)`).
- Settings `artwork_candidate_discogs_sources` (`review_discovery` default, `always`, `never`)
  and `artwork_a_side_album_search` (default true); desktop `ui/candidate_artwork_settings.py`;
  informationals in `ui/setting_details/artwork.py`.
- Test: `tests/unit/application/test_v0787_candidate_discogs_artwork.py`.

</details>

<details>
<summary><strong>Artwork of a Discogs-proved release</strong></summary>

- `_discover_candidate_artwork` passes `discogs_proof_release`. `ArtworkDiscoveryService.discover`
  never sends a `discogs-release-` / `discogs-master-` release ID to the Cover Art Archive and asks
  that Discogs release's images first (`_BoundDiscogsProofGateway`;
  `providers/discogs_release.discogs_proof_images`).

</details>

<details>
<summary><strong>Null pin fields</strong></summary>

- `automation/service.py` `_without_null_pin_fields` drops a null `image_id`, `image_url`,
  `sha256` or `perceptual_hash`; a null `image_id` without `image_url` or `image_path` is
  refused, naming it. `_artwork_choice_problem` runs in `_normalized_full_auto_artwork_choices`.
- Test: `tests/unit/automation/test_v0787_null_image_id_pins.py`.

</details>

<details>
<summary><strong>Reviewed-cover renditions and re-encoded pins</strong></summary>

- `automation/reviewed_cover_evidence.py`: `CoverFingerprint` / `cover_fingerprint` (which
  `_artwork_perceptual_hash` uses), `reencoded_match`, `PinFingerprints`, `FailedRenditions`,
  `rendition_acceptor`, `rendition_fallback_evidence`, `caa_rendition_order`.
- `ArtworkDiscoveryService.fetch_full_resolution` (`rendition_fallback`, `failed_urls`,
  `accept_rendition`, `rendition_report`); `_archive_renditions` puts the original first for a
  thumbnail pin.
- `AutomationService`: `_reviewed_artwork_evidence` (`_reviewed_artwork_match` wraps it),
  `_verify_reviewed_artwork_evidence`, `_checked_reviewed_cover`, `_reviewed_fetch_options`,
  `_settle_rendition_report`, `_pin_reference_hashes`, `_recorded_pin_references`,
  `_known_pin_fingerprint`, `_remember_pin_fingerprint`, `_cover_retry_pin_details` /
  `_seed_cover_retry_pin_details` / `_cover_retry_rendition_plan`;
  `_ArtworkPlan.reviewed_cover_evidence`, `_journal_cover_evidence`.
- Settings `reviewed_cover_caa_rendition_fallback`, `reviewed_cover_reencoded_pin` (desktop rows
  in `ui/rereview_settings.py`).

</details>

<details>
<summary><strong>Stored covers and pin fingerprints</strong></summary>

- `full_auto_reviewed_cover_resolution` = `store_first`: `AutomationService._stored_pin_resolution`
  (before step 4 of `_resolve_reviewed_artwork`) resolves a URL pin straight from the
  reviewed-cover store's exact copy of its bytes; None under `discover_first`, for a pin without
  URL and SHA-256, a host that is not the provider's, a Discogs thumbnail, or no stored copy.
  `_stored_larger_rendition`, `_prefetch_larger_rendition`,
  `reviewed_cover_store.larger_rendition_pin`, `tranche_operations._write_choice`;
  `_provider_limiter_wait_seconds`.
- `ReviewedCoverStore(fingerprinter=)` (the service passes `_cover_fingerprint_document`): entries'
  `fingerprint` / `fingerprint_of`, `fingerprint_for_pin` (`StoredFingerprint`, source `index` or
  `decoded`), `has_pin`. The module's `_INDEX_CACHE` is per root, keyed by the index file's size
  and mtime; readers never change it, writers use `_writable_index`.
- `AutomationService._stored_pin_fingerprint` feeds `_known_pin_fingerprint`,
  `_pin_reference_hashes` and `_reviewed_artwork_evidence`;
  `_ArtworkDiscoveryCacheEntry.thumbnail_sha256` serves `_held_preview_bytes`.

</details>

<details>
<summary><strong>Self-titled cover pins</strong></summary>

- `application/self_titled_cover.py` (`self_titled_cover_check`) runs first in
  `AutomationService._resolve_reviewed_artwork` through `_self_titled_cover_edition` (gateway
  `provider_runtime.create_discogs_release_gateway`; `_discogs_years` is the test seam).

</details>

<details>
<summary><strong>Kept-row covers</strong></summary>

- `reviewed_cover_replace_on` = `wrong_or_missing` (a kept row's cover is replaced only when wrong
  or missing): `_reviewed_cover_keeps_current`, `_confirmed_artwork_payload`,
  `COVER_REPLACE_REASONS` / `_pin_marks(replace_reason=)`,
  `_full_auto_embed_reviewed_cover_on_hold(keep_row=, replace_on=)`, `effective_cover_replace_on`,
  `RepresentativeCoverOperations.list_upgrades` (`upgrade_wanted`); the tranche verification
  reports `artwork_current_cover_kept`.

</details>

<details>
<summary><strong>Original-country front covers</strong></summary>

- `artwork_original_country_front` = `original_country`:
  `ArtworkDiscoveryService(original_country_front=)` (`_release_countries`;
  `_other_country_edition` in the rank key). Desktop: `ArtworkEditionSettingsGroup.country`.

</details>

<details>
<summary><strong>Representative covers</strong></summary>

- Keywords and same-name acts: `RepresentativePolicy.keyword_overrides` / `same_name_acts`,
  `RepresentativeQuery.keywords` / `content_class`, `RepresentativeArtworkService._keywords` and
  `chosen_deezer_artist`, `DeezerArtistGateway.artists`. Settings
  `representative_cover_keyword_overrides`, `representative_cover_same_name_acts`.
- Tie-ins (`representative_cover_tie_in` = `avoid_tie_in`, *Representative covers: film or TV
  tie-ins*: a film or TV tie-in or another person is avoided, else the act's own cover):
  `representative_artwork._mark_tie_ins` / `tie_in_reason` (`RepresentativePolicy.tie_in`).

</details>

<details>
<summary><strong>Generated covers</strong></summary>

- `providers/generated_cover.py`: `_family_for(text)` returns the bundled font when it covers
  every character (byte-identical covers), else the first installed font covering all
  (`_FALLBACK_FONT_FILES` in the platform's font folders, `installed_fallback_fonts`), else all of
  them by coverage, then the bundled one. `_covers` compares a glyph's mask with the font's
  missing-glyph box (U+FFFF), cached; `_Face` measures and draws runs (baseline anchor `ls` only
  for several fonts).
- `RepresentativeQuery.generated_text` / `.reviewer_fields` / `generated_cover_texts()` (the
  reviewer's slot first; `artist_only`, `album_only`); `context_id` includes `generated_text` only
  when not the default; `RepresentativeCoverOperations.discover(generated_text=)` (default: the
  setting `representative_generated_cover_text`).
- `automation/generated_cover_operations.py` (`render_generated_cover_document`) behind
  `AutomationService.render_generated_cover` (`artwork.generated.render`).

</details>

<details>
<summary><strong>Discovery completeness and search titles</strong></summary>

- `application/discovery_completeness.py` (pure) names every source a search could not search:
  `cooldown` (its provider's shared breaker is open, with the seconds left), `failed` or
  `deadline`; a source that answered (`succeeded` or `no_match`) was searched. Used in
  `_artwork_discovery_document` and `RepresentativeCoverOperations.document`; under
  `artwork_discover_cooldown` = `wait`, `discover_artwork` waits out a cooldown (default
  `report`).
- `domain/album_title.presented_album_title` handles a presenter's prefix;
  `provider_credit_names_another_act`; Discogs Various Artists masters of the album's own year
  (`artwork_discogs_various_artists_master`);
  `artwork_service.a_side_search_title(release_track_total=)`.

</details>

<details>
<summary><strong>Cover facts (the Albums view's Small cover and Mixed covers)</strong></summary>

What each track's embedded picture is, per inventory record.

- **Table.** `cover_facts` (migration `0083_cover_facts`, no ORM model; SQL in
  `db/cover_facts_repository.py`): `inventory_record_id` (primary key, `ON DELETE CASCADE`),
  `size_bytes`, `modified_time_ns` (the file identity it was read from), `facts_version`
  (`domain/cover_facts.FACTS_VERSION`; bump it to make every row stale), `status` (`picture`,
  `no_picture`, `picture_unreadable`, `tag_unreadable`), `width`, `height`, `byte_count`,
  `mime_type`, `sha256`, `fingerprint` (16 hex digits), `source` (`read`, `scan`), `read_at`
  (UTC, 32 characters). A shape check guards each status's columns (a `picture` has its size,
  bytes and SHA-256; `no_picture` and `tag_unreadable` carry none).

  **Current rows.** The upsert checks the record's size and modification time in the same
  statement. Since migration 0084, `trg_cover_facts_stale_identity` marks a changed file's row
  with `stale_at`. Summaries require both a clear `stale_at` and the current reader version.
  Inventory joins also check the file identity (`CURRENT_ROW_SQL`).
  `FACTS_VERSION` stays 1. Since 0.9.7 an oversized Matroska picture is a refused picture,
  not an unreadable tag. Migration 0199 marks stale, once, the Matroska and WebM rows stored
  as `tag_unreadable`, so the next **Read cover facts** reads only those files again.

  A covering index on the inventory was considered and not added; this design needs none. A later
  migration that rebuilds `inventory_records` must create the trigger again.
- **Reading one file.** `application/cover_fact_reader.read_cover_facts(path)` reads the picture
  through `audio/media.read_media_embedded_front_cover` (the front cover, else the first; a tag of
  another container under an `.mp3` name through that container's reader), then
  `facts_from_picture`: SHA-256 of the bytes, size from the image header
  (`plex_poster_state.image_size`), one decode for the dHash (`plex_poster_state
  .fingerprint_image`, the Plex poster checks' and reviewed-cover evidence's hash). A picture the
  reader refuses (`audio/id3_reader.EmbeddedPictureRefused`, raised by every format's reader:
  empty, over the size limit, a type its bytes contradict) or whose header does not read
  (or claims a side over 1,000,000 px) is `picture_unreadable`; a tag that does not parse is
  `tag_unreadable`; a file that cannot be opened raises `OSError` (mutagen's wrapped `IOError`
  too) and nothing is stored. `file_identity` / `changed_between` compare size, time and file id
  before and after the read.
- **The album rule.** `domain/cover_facts.summarize_pictures`: covered tracks group by SHA-256,
  then renditions (most-carried first) join the first group whose first rendition's dHash is
  within `MATCH_DISTANCE` (8 bits, equal to `plex_poster_state.MATCH_DISTANCE` by a test);
  `mixed` is more than one group; the short side is the majority group's (ties: the larger
  picture), within it the rendition most of its tracks carry (ties: the larger).
- **The contract** (`application/cover_facts.py`, fixed names and signatures shared with the
  Albums view): `CoverFactsCoverage`, `AlbumCoverSummary`, `cover_facts_coverage(factory)` (one
  aggregate over the Library scope, `library_scope`: the saved roots, available, not hidden) and
  `summarize_album_covers(factory, albums)`: above `WHOLE_TABLE_THRESHOLD` (20,000) record ids one
  pass over the current facts, else bounded `IN` chunks, through the session's DB-API cursor;
  albums of one picture skip the grouping. At the size of a large library (147,907 tracks, 22,269
  albums, synthetic facts; `tests/performance/test_v08xaf_cover_facts_scale.py`): about 0.36 s warm.
- **The read** (`automation/cover_facts_runs.py`): `select_targets` (the Library joined to its
  current facts, folder order; `paths`, `reread`, `include_unreadable`) and `read_targets`
  (`CHUNK` 32 files, `cover_facts_read_workers` threads, one short upsert transaction per chunk;
  `ReadControls`: `is_cancelled` between files, `hold` (the desktop's pause, per file),
  `writes_running` (waits between chunks; the service passes
  `ActivityRegistry.media_writes_in_flight`), `progress`, `stored`).

  Outcomes: each status, `unavailable`, `changed_during_read` and `changed_since_scan` (the file's
  identity is not the inventory's: not stored until a scan records the change), `failed`. One
  workflow outcome per read (`operation_kind` `research`: "Reading cover facts started for N
  files."), listed by Activity under Scans.

  `CoverFactsRuns` holds the five operations; `library.cover_facts.read` has a `RunSpec` (items
  hooks, stops between items, resumes `all`), `library.cover_facts.start` submits it (transport
  `cover_facts_start`; a paused run is resumed, a running one returned), `.cancel` cancels every
  active run, `.summary` groups the Library's albums by `library.albums.list`'s key
  (`library_albums`) and summarizes them (`min_pixels` defaults to the Albums view's
  `albums_small_cover_min_pixels` when that setting exists, else 300).
- **The scan hook.** `ScanService(cover_facts_at_scan=)` (from `scan_setting_options`) inspects
  with `inspect_media(path, keep_front_cover=True)` (the ID3 reader keeps the front cover it
  loaded on `InspectionResult.front_cover` / `.front_cover_refused`, transient, never compared or
  persisted) and stores `facts_from_inspection` in the scan's transaction
  (`store_scanned_in_session`, by normalized path; `ScanResult.cover_facts_recorded`). Other
  formats' pictures are left for the read; a file without pictures (`artwork_count` 0) is
  `no_picture` for any format.
- **The desktop.** `MainWindow.open_cover_facts_dialog()` shows
  `ui/cover_facts_dialog.CoverFactsPage` (0.9.9: on the shared `ToolShell`), which follows
  `MainWindow.cover_facts_read()`, a `CoverFactsRead` whose `OperationRunJob` runs
  `library.cover_facts.read` as an operation run (this window's service while it holds the
  writer, else the automation server). Pause ends the run's segment and keeps it in the database;
  Continue resumes it (the run selects the files still missing); Cancel discards its place.
  A `QTimer` copies `MainWindow._cover_facts_writes_running()` into a `threading.Event` that the
  service's `desktop_writes_running` hands the read. At start-up
  `MainWindow.follow_paused_cover_facts_read()` finds the newest run and attaches to a paused or
  interrupted one. Leaving the page does not stop the read; `MainWindow.closeEvent` calls
  `_shutdown_cover_facts()`, which pauses a read of the window's own service
  (`OperationRunJob.pause_for_close`). `MainWindow.cover_facts_changed` follows the page's
  `facts_changed` (after a read stored facts: paused, cancelled or finished). A finished read
  counts its albums with `cover_facts_summary(limit=1)`; `albums_requested` opens Albums on
  `small_cover` or `mixed_covers`. The Tools badge is
  `tool_states._cover_facts_state`.
- **Stale facts (migration 0084).** `trg_cover_facts_stale_identity` keeps a changed
  record's row and sets `stale_at` (fixed-width UTC; cleared when the record's size and time come
  back to the stored ones); a row is current exactly while `stale_at IS NULL` and its
  `facts_version` is the reader's. Every reader says so: `cover_facts_coverage` and
  `current_join_condition`, `_FACT_COLUMNS` / `_FACT_COLUMNS_READ_AT` (the summaries),
  `CURRENT_ROW_SQL` / `CURRENT_FACTS_SQL`, `CoverFactsStore.counts` (current rows by status and
  source, `stale` apart), `StoredFact.current_for`, `select_targets` (selects stale rows as
  missing), `album_index._read_record_facts` (coverage, `tracks_stale`), the summary operation,
  the Tools badge and the Albums count line. `test_v08xp_cover_facts_at_write
  .test_every_reader_ignores_a_stale_row_or_counts_it_apart` checks them all. The upsert clears
  `stale_at`; `carry_in_session` moves a row to a superseded projection's promoted record (stale
  unless that record has the facts' identity). `cover_facts.library_scope` leaves out records
  whose inspection failed (`FACTS_EXCLUDED_STATUSES`).
- **The read after a write (`cover_facts_at_write`).**
  `automation/cover_facts_at_write.CoverFactsRefresher`: `request()` never blocks (starts one
  daemon worker); the worker waits while `writes_running()`, then reads `stale_targets` (stale rows
  in the scope, oldest first, `MAX_PER_PASS` 2,000) with `read_targets` (no Activity row); a file
  whose read failed is skipped until its identity changes; `stop()` stops between files and joins.
  The service owns one (`AutomationService.cover_facts_refresher`), asked by
  `ActivityRegistry.add_write_listener` after every operation whose effect writes, and stopped
  first in `close()`; `may_write` is `AutomationService.derived_writes_allowed()` (the desktop's
  `derived_writes_gate` when set, else a server whose writes are accepted). The desktop's
  `ui/cover_facts_at_write.CoverFactsAtWrite` (made on the first `LibraryPage.refresh_summary`,
  parented to the window) notes on the GUI thread whether a write runs and whether the window may
  write, requests a read when idle, emits `stored` (forwarded to `cover_facts_changed`) and stops in
  `_shutdown_cover_facts` and on deletion.

</details>

<details>
<summary><strong>Use the album's main cover (Mixed covers)</strong></summary>

- **The grouping** is `domain/cover_facts.picture_groups` (the renditions of each picture, most
  carried first, groups most carried first), which `summarize_pictures` uses too, so the plan and
  Mixed covers group alike.
- **The plan** (`application/mixed_covers.py`, read-only, the database only):
  `plan_mixed_covers(factory, rules, keys=None)` reads:
  - the album index (`read_album_index`, remembered);
  - the records' current facts with their status (`cover_facts.current_facts`);
  - the tracks' paths and identities (`album_tracks`);
  - the per-record stand-ins and waiting covers (`ALBUM_CACHE.record_facts`);
  - the active reviewer cover decisions (one bounded `IN` query; `keep_current` makes a
    *kept* cover).

  `plan_album` decides per album:
  - `compilation` (`album_index.is_compilation_album`, the Various Artists names, under
    `mixed_covers_compilations` `leave`);
  - `not_mixed`;
  - then the main group by `mixed_covers_main_cover` (stand-ins never vote; a tie of groups, or
    under `album_folder` of folders, is `tie`; no voter is `stand_in_only` /
    `no_main_in_folder`);
  - the largest rendition of the main group that a non-stand-in track carries (pixels, bytes,
    album order) and its record as the source;
  - `small` under `albums_small_cover_min_pixels`;
  - then the odd tracks (current facts, another group, no picture or `picture_unreadable`;
    `tag_unreadable` and tracks without facts are counted, never offered);
  - `nothing_to_write`;
  - `too_many` (over 500).

  On a library copy of 22,269 albums (2,375 Mixed covers albums): one album 3 ms, 500 albums
  0.3 s, every Mixed covers album 1.9 s warm once the album reads are remembered.
- **The Albums view's states**: `AlbumRules.mixed_covers_compilations`; `album_states` sets
  `mixed_covers` false and `mixed_compilation` true for a compilation left out;
  `cover_facts_runs.summary_document(compilations=...)` counts alike
  (`mixed_compilations_left_out`).
- **The operations** (`automation/mixed_covers_operations.py`, `MixedCoversOperations`):
  - `plan` pages the plan;
  - `preview` re-plans the named albums, reads every track's compilation flag
    (`read_media_compilation_flag`, majority) under `leave`, checks the source's and each odd
    track's identity against the inventory, reads the main cover with
    `cover_fact_reader.read_front_picture` (its SHA-256 must be the facts'), and holds a
    `_HeldPreview` (used once, 15 minutes, at most 16 per service, on
    `AutomationService._mixed_covers_held`) under a confirmation id hashed from the binding;
  - `execute` takes it, compares the write settings, checks `record_ids` against the offered
    tracks, re-reads each album's main cover and every chosen track's identity, and builds one
    `_ArtworkPlan` per album and container (`media_format_for_path`): provider `local`, the
    `mp3art:` reference (`local_artwork.embedded_artwork_url`), `_embedded_artwork` with the
    target's format, `capture_source_identity` of every target, scope `exact`, `cover_only`;
    then `_execute_confirmed_artwork_plan` (no Plex sync per plan; one
    `_automatic_plex_after_apply` at the end).

  The result's `undo` lists every `operation_id` for `artwork.undo`. Activity folds the
  transactions into one row by its run rule (artwork writes less than ten minutes apart).
- **The desktop** (`ui/mixed_covers_flow.py`): `MixedCoversFlow` (a child of `AlbumsController`;
  one `TaskRunner`, one automation service per run, kept between preview and write); `read_pictures`
  scales the main covers (440 px) and the odd tracks' covers (96 px) on the worker with `QImage`;
  `mixed_covers_spec` builds the `WriteConfirmationSpec` with `cover_sections` and
  `count_label`; `confirm_cover_choices` returns the checked record ids. `window_host(window)`
  lends the window's service factory, write blocker (read-only, then
  `reviewer_decisions_controller.cover_only_write_blocker`: Safe Mode, an active job),
  `reviewer_decisions_controller.on_cover_only_changed`, `shell.announce` and
  `_show_operation_warning`; `ui/library_page.py` passes it to the Albums view as `main_covers`.
  `MainWindow._cover_facts_writes_running` asks `albums_controller.writing`.
  `AlbumsController` reads the selected album's plan with its tracks (`details_runner`) when the
  album is Mixed covers and sets `DetailsFacts.main_cover` (`reading`, `offer`, `better`, `none`,
  and `choose`).
- **Cover ties** (`MixedCoverRules.ties` from `mixed_covers_ties`): `plan_album` counts votes
  without stand-ins and takes every group with the top count as a candidate (under
  `album_folder`, the union of the leaders of the folders tied for most tracks). One candidate is
  the main cover as before. Several under `leave` are `tie`; under `ask` each candidate is planned
  by the nested `finish(index)` (main cover, small check, odd tracks, bounds) into a
  `CoverCandidate` (its `choice` is its picture's SHA-256), and the album is `needs_choice`
  (`skipped` None, `main` None, `candidates` set) unless every candidate is left out (then the
  first one's reason).

  `plan_album(..., choice=sha)` takes the candidate whose group holds that rendition as the main
  cover (keeping `candidates`), and a choice naming no candidate is `choice_mismatch`.
  `plan_mixed_covers(..., choices=)` passes each album's.

  In the operations:
  - `_choices_argument` validates the map (64 lowercase hex digits, keys among the preview's);
  - `_HeldAlbum.choice` enters the binding (so the confirmation id);
  - `_HeldPreview.choices` is what an execute's optional `choices` must equal;
  - the `keys` rebuild previews with the same choices.

  A `needs_choice` album gets the compilation-flag check and is documented, never held.

  On the desktop, `mixed_covers_spec` turns it into a `CoverSection` with `key` and `candidates`
  (`CoverCandidateOption`: the picture with a short caption and the full one as its tooltip, its
  `choices`, a `note` when it cannot be picked); `WriteConfirmationPanel` draws the cards with an
  exclusive `QButtonGroup`, rebuilds the section's rows on `_pick`, and `confirm_cover_picks`
  returns a `CoverDecision` (keys and picks). With picks, the flow's `_write_with_picks` previews
  the confirmed albums again with them, keeps the confirmed tracks that preview offers under the
  expected main cover (`tracks_dropped` counts the rest) and executes its confirmation;
  `last_unpicked` names the tied albums left unpicked.

  On the same library copy: 535 ties (503 two-way, 30 three-way, 2 four-way); the plan of all
  2,375 Mixed covers albums takes 2.6 s warm with the candidates against 2.5 s under `leave`.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [The write path](the-write-path.md) · Next: [Genres: junk genres, the genre rules and the genre repair](genres.md)
