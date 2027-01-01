# Artwork and covers

**[Automation](../automation.md)** · Previous: [Full Auto, batches and tranche jobs](full-auto.md) · Next: [Duplicates](duplicates.md)

Cover discovery and ranking, embedding, cover-only writes, reviewed and reviewer-chosen covers,
retries and upgrades, representative and generated covers, and folder artwork.

## Discovery, ranking and embedding

`artwork.discover` returns the ranked candidates plus `recommended_candidate` and a human-readable
`recommendation_basis`. Each candidate retains distinct thumbnail and full-image URLs and
`another_act`, set for another act's album of the same title without release context, which is never
recommended. Clients must label a decoded thumbnail's dimensions as preview dimensions rather than
treating them as the maximum source resolution; a bounded dimension-bearing full-image URL may
additionally report the available source size. The recommendation favors approved front covers and
then the highest verified preview resolution; the embed preview retrieves the selected provider's
original-resolution bytes.

**Edition-aware ranking.** Reviewers replace recommended covers such as a single's artwork that
two stores agree on, archive-collection and deluxe edition strips, a reissue banner, an obi strip,
a promo sticker or a holiday edition's photo. The ranking therefore weighs edition evidence before
cross-provider agreement:

- Only a front cover is recommended. A Cover Art Archive image counts as a front only when typed
  `Front`; a disc (`Medium`), back, booklet, obi, sticker or other scan is never recommended, even
  when no front exists (`recommended_candidate` is `null` and Full Auto skips the cover). A second
  clean `Front` scan of a release (the sleeve without its obi or sticker) is a front cover too.
- Edition tiers rank first: a provider album title marked single, EP, deluxe, anniversary, limited,
  expanded, promo, special/collector's/legacy edition or bonus (2), a remaster or "version" (1), or
  a title other than the candidate album (3, ignoring spacing, punctuation, a leading "The" and
  trailing qualifiers); a Cover Art Archive front that also carries an obi, sticker, spine or other
  type (2); and a Cover Art Archive cover of another edition, or of the matched release when its
  date is later than the original release date (a reissue), whose design differs from the album's
  MusicBrainz representative cover or original-era own-release cover (1). A word the album title
  itself contains is not a marker.
- A design (a cross-provider agreement group) takes the best tier among its members, so an
  "Expanded Edition" store master of the original sleeve still outranks the archive's scan of it;
  within one design an unmarked entry precedes an edition-titled one. A design that an entry marked
  Single/EP of the album's own name shares is that single's (2) unless the album's own archive cover
  shows the same design.
- Within a tier the established order applies: more agreeing providers, a larger copy of a tiny
  scan, a store's digital master over a physical scan, then Cover Art Archive, catalogs, local/Plex.

`artwork.discover` sends the candidate's release and original release dates to the ranking, so the
desktop, API, MCP and CLI rank identically. A replay test of saved discovery documents
(`tests/unit/application/data/artwork_prereview_tranche18.json`) pins the ranking against
reviewers' choices: where the discovery metadata can decide, the reviewer's cover (or the same
standard sleeve without its obi) is recommended and accepted picks stay unchanged; where a release
has no front cover nothing is recommended.

A full-size Cover Art Archive original that fails with HTTP 5xx falls back to the largest thumbnail
(1200 px) of the same image ID — the already validated preview when it is that rendition. Provenance
keeps the requested original URL and records the thumbnail as the final URL. The shared service runs
exact-release/release-group Cover Art Archive, local/Plex context, credential-free strictly matched
Apple and Deezer catalogs, and enabled optional structured catalogs in a bounded parallel first
wave, so desktop, MCP, HTTP API, and CLI callers receive the same speedup and stable final ordering.

The saved limit is one to eight sources (six by default). Fanart.tv, TheAudioDB, Last.fm, and
guarded Brave Image Search use OS-keyring references. Brave results require manual review for Full
Auto unless its separate disabled-by-default policy is enabled.

[Last.fm covers](../user-guide/providers-and-accounts.md#lastfm-covers) default to off. Only a
person in desktop Settings can turn them on after reviewing Last.fm's image terms. CLI, HTTP and
MCP clients may read `lastfm_enabled`, keep it on or turn it off. An off-to-on `settings.update`
fails as a whole. Loading a named or portable profile skips just that switch and reports it
in `warnings`. No parameter grants consent.

When a candidate, recommendation or write preview comes from Last.fm, display its `credit` and
`attribution`. Each has `text` and `url`. **Data from Last.fm** links to the album when
available. [Powered by AudioScrobbler and Last.fm](https://www.last.fm/) links to the homepage.
These URLs are for display only. They do not identify the image to pin or fetch.

Dependent edition and linked-release searches remain ordered and expand a sparse result with fewer
than three structured choices. Preview renditions validate concurrently within the same worker and
byte budgets. Their image-CDN traffic uses an independent two-request-per-second ceiling, and every
transport shares a bounded 48 MB in-process cache of fully decoded safe renditions.

Repeating a search or researching several tracks from the same album can therefore reuse previews
without another image download while metadata APIs continue to honor the saved provider rate.
Selection cancellation is implemented inside this shared service rather than only in Qt: pending
provider/preview futures are cancelled and an uncooperative in-flight bounded request is detached,
so MCP, API, CLI, and desktop callers all receive prompt cancellation without accepting a late
result. Generic `cover.jpg`/`folder.jpg` files are accepted only when the folder hierarchy
identifies the requested album.

In heterogeneous buckets such as `Unsorted`, only artwork from an exact tagged same-album sibling
is eligible; a stale image from another album cannot leak into the candidate set.
`artwork.embed.preview` also resolves accessible inventory tracks whose normalized current Album and
album owner, or current Review proposal Album and artist, exactly match the selected proposal. If
the proposal has no replacement Album/artist, the source's current album identity is used. Its
confirmation-bound response includes `cohort_count` and `cohort_paths`, and recovery capacity covers
the complete set.

Preview reuses the exact immutable discovery and full-resolution payload retained in byte-bounded
process memory. `artwork.embed.execute` consumes that single-use plan without another provider
search or image download, revalidates every cohort source identity, then gives every member its own
authorization, verified backup, append-only transaction, projection, and receipt. The response
retains the primary receipt fields for compatibility and adds `receipts` for complete per-file
History/Undo handling. Album-title-only matches are never used, and the operation is bounded to 500
tracks.

With the companion image settings enabled, standalone artwork embed and cover-only previews
also return `companion_images`. Each row binds the exact output path, byte count, SHA-256,
dimensions and role to the cover confirmation. A verified single-album folder can receive a
full-size `Folder` original when the embedded cover is capped, a `back` image, and `disc`
or numbered disc images. An occupied role name across supported extensions stops the paired
write. Execute reports each image's journal and status. Use `artwork.undo` on the linked
parent operation to reverse its exact companion writes.

If a later member fails closed, the result truthfully includes `partial_failure`, `failed_paths`,
and all earlier committed receipts; Full Auto adds those paths to `artwork_retry_paths` and
`artwork_retry_required_count`. A failed current path is not counted as artwork embedded.

`recovery_paths` lists the failed files that may have changed and could not be put back.
`partial_failure` then names such a file first. Its record is in Activity.

Profile v118 includes `artwork_selection` and `artwork_replacement`. Use
`automation call settings.update` with an input file, HTTP `PATCH /v1/settings` or MCP
`settings_update`. The same changes object works on each interface.

```json
{"changes":{"artwork_selection":"high_confidence","artwork_replacement":"higher_confidence"}}
```

The default `ranked` retains the existing selection rules. `manual` leaves the choice to
the reviewer. With `high_confidence`, Full Auto binds the exact candidate, release, image,
embedded SHA-256 and reason in `preview.automatic_covers` before confirmation. An entry
with `action` set to `review` reserves no artwork write. Only an approved primary front
listed by the exact original Cover Art Archive release qualifies. `higher_confidence`
requires evidence for a weaker prior automatic choice. `better_quality` checks the same
picture and an increase in both dimensions. A reviewed selection uses its own rules.
`field_policy_cover`, permissions and saved cover decisions remain in effect.
For a local choice with no catalog release, the release reference is the reviewed context.
Use `settings.get` to read the saved values.

The manual preview preference `artwork_scope` travels in settings profile v118.
Use `settings.get` and `settings.update` from the CLI, API or MCP to choose `ask`
(the existing Review prompt), `selected` or `album`. A change invalidates pending
cover previews. The preference cannot authorize more files in an automation request.
Continue to supply the operation's own `scope` and review the returned paths.
Cover-only requests still default to `exact`.

<a id="artwork-embed-scope"></a>
**Exact artwork scope.** `artwork.embed.preview` and `artwork.embed.execute` take an optional
`scope`: `cohort` (the default, the behaviour above) or `exact`, which binds only the given `path`
(`cohort_count: 1`, `cohort_paths` = that path, `cohort_shareable: false`, `cohort_scope_reason`
"Exact scope requested: …") without resolving the album cohort at all. Why: replacing the stale
covers of reviewed files with the cohort scope would also write backup copies and other folders of
the same albums. The preview returns `scope`, and its confirmation is bound to it:
`artwork.embed.execute` must name the same `scope` (omitted means `cohort`), otherwise it is refused
and the confirmed plan stays unconsumed.

Every transport takes the argument: HTTP `POST /v1/artwork/embed/preview|execute` and `POST
/v1/operations/artwork.embed.preview|execute` (`"scope": "exact"`; any other value is rejected), the
MCP tools `artwork_embed_preview`/`artwork_embed_execute` and `beatneat automation call
artwork.embed.preview --input-file embed-preview.json` with `{"path": ..., "scope": "exact", ...}`.
The desktop embed keeps the cohort scope. Full Auto has always used the exact scope internally.

## Apple collection releases

For a namespaced `itunes-collection-<id>` Review release, discovery uses only the exact Apple
collection lookup. It rejects a different ID, artist, album edition or provider URL rather than
falling back to similar albums, CAA or Plex/folder context. The response adds nullable
`collection_binding` containing `release_id`, `artist` and `album`.

For example, a synthetic binding is `{"release_id":"itunes-collection-402","artist":"Fixture
Artist","album":"First Album"}`. The shared preview revalidates this binding against current Review
authority before downloading full-resolution bytes; stale or legacy-unbound discovery fails closed
for this lane. The final authorization transaction rechecks the binding after confirmation,
rejecting changed Review evidence even when source bytes and the preview ID are unchanged.

There are no new request arguments, commands, capabilities or database schema. Desktop, CLI, MCP and
HTTP use the same service and transaction checks.

A missing exact cover leaves an actionable retry and does not authorize another release. Full Auto
still writes only its individually validated source, not album siblings.

## Album changes that keep the old cover

**Album changes that keep the old cover.** Plex shows the embedded cover, so a file retagged from
the "Monster TV Rap Hits" compilation to the single "Can't Get Enough" kept showing the
compilation's cover. When Full Auto writes an album change to a file that has a cover and embeds no
new one, the item reports `artwork_stale: true` with `artwork_stale_reason` — `no_safe_candidate`
(no front cover was offered), `reviewed_choice_unavailable` (the reviewed cover could not be used)
or `provider_error` — sets `artwork_retry_required`, adds its final path to `artwork_retry_paths`,
needs attention, and the batch counts it in `artwork_stale_count` (the activity summary and the
desktop Full Auto panel name it too). A reviewer's `keep_current` choice is not reported.

A single `review.apply.execute` that changes the album without a cover (`artwork_action:
"preserve_existing"`) returns `artwork_stale: true`, `artwork_stale_reason: "preserve_existing"`,
`artwork_retry_paths` and a warning, unless the embedded cover is exactly one an artwork transaction
wrote for this file after the current approval (Approve & Apply); otherwise `artwork_stale` is
`false`. The old cover is never removed automatically: embed the new album's cover with
`artwork.embed.preview`/`execute` or retry the listed paths. Bulk Apply does not report it yet.

<a id="reviewer-chosen-covers-0752"></a>
## Reviewer-chosen covers

Artwork discovery offers only covers a provider describes for the Review candidate. A live recording
of a concert ("1999-12-31 Venue, City"), a "Test Tones" or a "Comedy" album under Various Artists
has none, so the reviewer names the image. `artwork.embed.preview` and `artwork.embed.execute` take,
instead of a discovered image's `provider_key` and `image_id`, exactly one of:

- `image_path`: an absolute local or UNC path of a `.jpg`, `.jpeg` or `.png` file (a photo the
  taper put in the show folder, such as `show.pic01.jpeg`, or an image the operator
  prepared). It must be a regular file (no symbolic link or reparse point) of at most 25 MB whose
  size and modification time do not change while it is read, hold a JPEG or PNG by its bytes and
  decode completely within 16,384 px a side and 40 megapixels: the checks a provider image passes.
  No provider and no online lookup is involved.
- `image_url`: an HTTPS image on the Cover Art Archive (`coverartarchive.org/release/...`,
  `archive.org/download/mbid-...`), Apple (`*.mzstatic.com/image/...`), Deezer
  (`cdn-images.dzcdn.net/images/cover/...`) or Discogs (`i.discogs.com`) image hosts, for example
  the act's other album found by searching. An optional `provider_key` (`coverartarchive`,
  `itunes`, `deezer`, `discogs`) must name the host's provider. The provider's own image client
  fetches it (the allow-list on the request, on every redirect and on the final address; the image
  rate limit; 25 MB; the same decode); a Cover Art Archive original that fails falls back to its
  1200 px thumbnail as for a discovered cover. Online lookups must be on.
- an optional `sha256` (64 hex digits): for `image_path` the file's content must have it; for
  `image_url` the download or the embedded rendition must have it (the reviewed-URL rule).

`scope` works as for every cover (`exact`, or the default exact same-album `cohort`). The preview
returns `provider_key` (`reviewer_file` for a file, the host's provider for a URL), a derived
`image_id`, the planned rendition's `payload_sha256` and `reviewer_image`:

```json
{"confirmation_id": "9c1e...", "provider_key": "reviewer_file", "image_id": 4417208337310729,
 "payload_sha256": "5be0...", "selected_width": 1600, "selected_height": 1200, "scope": "exact",
 "reviewer_image": {"kind": "image_path",
   "path": "D:\\Music\\Artist\\1999-12-31 Venue, City\\show.pic01.jpeg",
   "url": "file:///D:/Music/Artist/1999-12-31%20Venue,%20City/show.pic01.jpeg",
   "sha256": "e3b4...", "size_bytes": 482113, "modified_time_ns": 1782345678000000000,
   "content_type": "image/jpeg", "width": 1600, "height": 1200,
   "provider_key": "reviewer_file", "image_id": 4417208337310729}}
```

`artwork.embed.execute` names the same image (`image_path` or `image_url`, or the returned
`provider_key` and `image_id`), the `confirmation_id` and the scope; a `sha256` given there must be
the one the preview bound. It writes the plan's rendition (a URL is not downloaded again) and
refuses, with nothing written, when the file no longer holds the bound content ("The chosen image
file changed since it was reviewed ..."); the consumed confirmation is gone, so preview again.
The journal records provider `reviewer_file` with the file's `file:` URL (or the URL's provider
and final address) and the payload SHA-256; History, Undo, recovery and the Plex poster follow-up
are those of every cover embed.

Every transport takes the same arguments:

```bash
# HTTP typed route (a refusal is a 400 with the reason)
curl -s -X POST http://127.0.0.1:8765/v1/artwork/embed/preview -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"path":"D:\\Music\\Artist\\1999-12-31 Venue, City\\01 Opening Song.flac",
       "candidate_id":"<manual-values candidate>",
       "image_path":"D:\\Music\\Artist\\1999-12-31 Venue, City\\show.pic01.jpeg",
       "scope":"cohort"}'
# generic operation
curl -s -X POST http://127.0.0.1:8765/v1/operations/artwork.embed.preview \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"arguments":{"path":"...","candidate_id":"...",
       "image_url":"https://coverartarchive.org/release/<mbid>/<image id>.jpg"}}'
# terminal
beatneat automation call artwork.embed.preview --input '{"path":"...","candidate_id":"...","image_path":"..."}'
```

MCP: `artwork_embed_preview` / `artwork_embed_execute` with `image_path`, `image_url` and
`sha256` (`image_id` and `provider_key` are optional there). The desktop Review artwork panel
offers **Choose Image File…** and **Use Image URL…** next to Embed; the image joins the gallery
after the discovered covers and is embedded through the same confirmation.

**Full Auto.** `artwork_choices` maps a batch path to `{"image_path": ..., "sha256"?}` or
`{"image_url": ..., "provider_key"?, "sha256"?}` (without `image_id`; with `image_id` an
`image_url` is the reviewed URL of a discovered image). `library.full_auto.preview`
validates the file and binds its SHA-256 into the `preview_id` (`preview.artwork_choices[]` shows
`image_path` and `image_sha256`), so a file changed before `execute` refuses the confirmation.
At the track's write the file is read again: the item reports `artwork_choice: "reviewed"`,
`artwork_choice_source` `image_path` or `image_url` and `artwork_choice_image`; a missing, invalid
or changed file is `reviewed_choice_unavailable` (the album change is still written and the path
joins `artwork_retry_paths`), a URL that cannot be fetched is a provider error as for any chosen
cover. A reviewer's image file is never a Full Auto choice unless it is named here. A typical
concert recording: `review.approve_values` (album "1999-12-31 Venue, City", the show's artist, an
evidence note), then Full Auto with `{"<path>": {"image_path": "<show folder>\\pic01.jpeg"}}` for
each track of the show.

Limits: a provider's `image_id` alone cannot fetch an image no discovery offered (a Cover Art
Archive image id needs its release; give its URL); only the four hosts above are accepted for a
URL; an `independent-original-album` (Apple collection) candidate still takes only its
collection's cover; and, as for every artwork plan, the confirmation lives in the process that
previewed it (a terminal `automation call` can preview, while execute needs the same HTTP, MCP or
desktop process).

## Reviewed covers at write time

**Reviewed covers at write time, and standardized names another file holds.** A reviewed cover
must not be refused just because the batch's pre-review was evicted from the remembered
discoveries, or because only a same-album track of the batch was offered it; and a written item
that keeps a non-standard name must say why (see
[business logic](../business-logic/safety-gates.md#reviewed-cover-evidence)).

- `artwork.discover`, `artwork.discover_many` and every discovery Full Auto runs also keep, in the
  serving process, which covers the discovery offered (no preview bytes) with the candidate's album
  (release group, release, album and act): 12 hours, at most 2,048 discoveries and about 16 MB, the
  oldest first. The remembered discoveries with previews are unchanged (one hour, 256 discoveries,
  48 MB). A cover adopted into a discovery is not recorded as offered.
- `library.full_auto.execute` looks for a reviewed `artwork_choices` cover (provider and image ID)
  in this order and embeds the first match: this candidate's remembered discovery of the unchanged
  file (no `artwork_choice_source`); what its pre-review offered (`pre_review_discovery`; a folder
  or Plex cover only while the file is unchanged); what a discovery offered another track of the
  same batch whose candidate names the same album (same release group, else the same release, else
  the same album and album artist or artist as displayed; catalog covers only:
  `album_sibling_discovery`, with `artwork_choice_sibling_path`); a remembered discovery of an
  earlier candidate of the unchanged file (`remembered_discovery`); a fresh discovery of the
  candidate (no `artwork_choice_source`); the reviewed `image_url` with its `sha256`
  (`reviewed_url`). A cover found in a pre-review needs no fresh discovery. The embed preview,
  provenance, provider allow-list and plan checks apply unchanged.
- A cover none of them offers is not embedded (`artwork_stale_reason`
  `reviewed_choice_unavailable`). The warning reads *The reviewed artwork (<provider> <image id>) is
  no longer offered for this candidate; no cover was embedded. Checked: ...* and names each check;
  the item adds `artwork_choice_checks`, a list of `{"discovery", "result", ...}`: `this_candidate`
  (`not_remembered`, or `not_offered` / `file_changed` with `kind` `remembered` or `pre_review`,
  `discovered_at`, `offered_count`), `album_siblings` (`no_other_tracks`, `album_unknown`,
  `not_remembered` or `not_offered`, with `paths`), `earlier_candidates` (`not_remembered` or
  `not_offered`, `count`), `fresh` (`failed` with `error`, or `not_offered` with `offered_count` and
  `failed_sources`) and `reviewed_url` (`not_supplied` or `host_not_allowed`) and
  `self_titled_edition` (`year_mismatch`, with `discogs`, `discogs_year` and `album_years`), checked
  first ([audits of release facts](tags-names-and-identifiers.md#audits-of-release-facts-and-track-totals)).
- When another file holds the standardized name of a write, the file keeps its name and the occupant
  is only read (never deleted, moved or renamed; no numbered name). `filename_collision` describes
  it:
  - `path` (the occupying file), `compared_with` (the written file after a write, the source in a
    preview), `in_library`, `size_bytes` and `same_size`;
  - `byte_identical` (whole-file SHA-256, compared when the sizes agree);
  - `audio_identical` (the MP3 audio without ID3 tags, compared when the lengths agree);
  - `fingerprint_identical` (the Chromaprint stored for both Library records).

  `null` is unknown. `review.apply.preview` adds `filename_collision` next to
  `skipped_occupied_destination`; `review.apply.execute` returns both (`null` without a skip) and
  adds the warning *Filename update was skipped: the standardized name is taken by "<path>" (a
  byte-identical copy | the same audio with other tags | the same audio fingerprint, other audio
  bytes | other audio | not compared); "<name>" kept its name. Neither file was deleted, moved or
  renamed; decide about the duplicate.*

  `review.apply.bulk_preview` adds `filename_collisions`; `review.apply.bulk_execute` adds
  `skipped_occupied_destinations`, `filename_collisions` and the warnings.
  `library.full_auto.execute` items (a tags write, the single rewrite with a cover, or a rename-only
  pass) add `filename_collision`, the warning and `requires_attention`; the result adds
  `filename_collision_count` and the activity summary names the count.

## Reviewed covers on a kept album

A file whose album is already right can still carry the wrong cover (for example a compilation's
sleeve on a single's album), so a reviewed cover (every `artwork_choices` form except
`{"keep_current": true}`) is embedded on a kept album too, not only when the file has no cover, its
album changes or a written twin's cover applies, with the same
evidence, SHA-256 binding, allowed hosts, provider policy and exact scope; a track with a reviewed
cover never takes the trusted-local Plex fast path. Without a choice a kept album's cover is still
never replaced, `keep_current` keeps it, and a preserved release (`release_preserved`) keeps it.
([The rules](../business-logic/safety-gates.md#reviewed-cover-kept-album-0764).)

An item whose reviewed cover replaced the cover of a kept album reports
`"artwork_choice_replaced_current": true` (`artwork_choice_replaced_current_count`). An item
whose reviewed cover was not embedded, for any reason, reports it and requires attention:

```json
{"path": "D:\\Music\\...\\B.W. Stevenson - My Maria.mp3", "outcome": "applied",
 "artwork_embedded": false, "requires_attention": true, "release_preserved": true,
 "artwork_choice_not_applied": true, "artwork_choice_not_applied_reason": "release_preserved",
 "artwork_choice_not_applied_message": "The reviewed cover from artwork_choices (deezer image 1000001) was not embedded: Full Auto wrote only the confident identity fields and kept the release fields, the cover among them (release_preserved); approve the release in Review, or embed the cover with artwork.embed (scope exact). The file keeps its current cover."}
```

Reasons: `release_preserved`, `reviewed_choice_unavailable` (no evidence offers it, with
`artwork_choice_checks`; or a reviewer image file changed), `reviewed_image_mismatch` (the download
is not the reviewed SHA-256), `provider_not_allowed` (`allow_web_artwork_in_full_auto` off for a
web-search cover), `provider_error` (the fetch, check or write failed; `artwork_retry_paths`),
`track_held` (the track ended before its cover step: `manual_release_review`,
`provider_retry_queued`, `write_refused`, `source_recovery_required`, `verified_as_is`, ...) and
`track_failed`. The result adds `artwork_choice_not_applied_count` and
`artwork_choice_not_applied_paths` (the items are also in `attention_count`); `batch_completed` adds
`artwork_choice_not_applied_count`; the event stream adds
`{"event": "artwork_choice_not_applied", "path", "reason", "outcome", "requires_attention": true, "message"}`.
A written album change whose reviewed cover is not embedded is also `artwork_stale`.
`proposed.artwork.label` is "Reviewed cover" for a reviewed discovery cover.

Every transport returns the same result: HTTP `POST /v1/library/full-auto/execute` and
`POST /v1/operations/library.full_auto.execute`, MCP `library_full_auto_execute`, and
`beatneat automation call library.full_auto.execute`. The preview, its `preview_id` and its
arguments are unchanged: `preview.artwork_choices` lists the covers execute embeds. No setting:
an explicit per-file choice always wins (`keep_current` keeps a cover; leave a path out to keep
Full Auto's own rule).

## Reviewed covers, cover editions and compilation albums

A reviewed cover named by URL can fail to download or be served later as other bytes (most often a
Cover Art Archive thumbnail). The rules below keep such covers usable and never let one hold up an
album change. Business rules and settings:
[reviewed covers](../business-logic/safety-gates.md#reviewed-covers-0769).

**Sibling renditions.** A reviewed Cover Art Archive URL (the original, `-250`, `-500` or `-1200`,
or an archive.org item URL) that fails tries the image's other renditions and the original,
never the failed one again. The SHA-256 binding stays: exact for the pinned rendition, else the
same picture within `_REVIEWED_ARTWORK_PIXEL_TOLERANCE` (64-bit difference hash, at most 8 bits).

**The viewed image's hash.** An `artwork_choices` entry or an `artwork.embed.preview` request may
name the `perceptual_hash` of the image the reviewer looked at (16 hex digits; `artwork.discover`
reports it for each preview). It needs `image_url` (or `provider_key` and `image_id`) and
`sha256`. A fresh download whose hash is within the tolerance of it is accepted:

```json
{"artwork_choices": {"D:\\Music\\...\\Shannon - Let the Music Play.mp3": {
  "image_url": "https://coverartarchive.org/release/.../12345-1200.jpg",
  "sha256": "9f2c...", "perceptual_hash": "c3c3e1f0f0e1c3c3"}}}
```

Every embed of a reviewed cover reports how it matched: `reviewed_cover_match` (preview) or
`artwork_reviewed_cover_match` (Full Auto item) is `exact`, `held_preview`, `reviewed_cover_store`
or `viewed_perceptual_hash`.

**The reviewed-cover store.** `library.full_auto.preview` with `artwork_choices` fetches and checks
each reviewed cover named by URL and SHA-256 now and keeps the accepted bytes in a bounded
content-addressed store in the data folder (`reviewed-covers/objects/<sha>`, an index of pins; every
read is checked against its SHA-256 and decoded again). The preview reports `reviewed_cover_store`
(`checked`, `stored`, `already_stored`, `failed`, `items`). Writes and embed previews store the
covers they accept too.

A pin the store keeps exactly is answered from it without a download, and a download that fails or
keeps serving other bytes falls back to it (`reviewed_cover_from_store`). Setting
`full_auto_reviewed_cover_store` (on).

<a id="cover-retries"></a>

**Cover-only retries.** When a reviewed cover still cannot be obtained at the write, the approved
album and tags are written anyway and the cover is recorded for a cover-only retry (setting
`full_auto_reviewed_cover_retry`, on; a preview with `artwork_choices` binds it). The item reports
`cover_retry_pending`, `cover_retry_path` (the file as written), `cover_retry_reason`
(`provider_error`, `reviewed_image_mismatch`) and `cover_retry_message`; the result
`cover_retry_pending_count` and `cover_retry_pending_paths`; the event `cover_retry_pending`.
With the setting off the album change is deferred until the cover can be fetched.

| Interface | List | Preview, execute, dismiss |
|---|---|---|
| HTTP | `GET /v1/artwork/cover-retries` | `POST /v1/artwork/cover-retries/preview`, `/execute` (`confirmation_id`), `/dismiss` (`paths`) |
| MCP | `artwork_cover_retries_list` | `artwork_cover_retries_preview`, `_execute`, `_dismiss` |
| CLI | `automation call artwork.cover_retries.list` | `automation call artwork.cover_retries.preview` (etc.) |

```sh
beatneat automation call artwork.cover_retries.preview --input '{}'
beatneat automation call artwork.cover_retries.execute --input '{"confirmation_id": "..."}'
```

Execute resolves each cover as Full Auto does (its discovery evidence, the reviewed URL with its
sibling renditions, the SHA-256 or `perceptual_hash`, the store) and embeds it through the
`artwork.embed` path with scope exact (backup, verification, journal, Undo). Items are `embedded`,
`already_embedded`, `failed` or `skipped` (`source_unavailable`, `source_changed`); the result adds
`embedded_count`, `already_embedded_count`, `failed_count`, `skipped_count`, `remaining_count`
and `plex_sync`. The list is the `app_settings` document `reviewed-cover-retries-v1` (no
migration).

**Cover editions.** With `artwork_edition_ranking` (on) `artwork.discover`, `discover_many`, the
embed previews and Full Auto rank the album's own edition first: a store's explicit or clean
edition (Deezer `explicit_lyrics`, Apple `collectionExplicitness`; images add `explicitness`) that
is not the candidate's ranks below the one that is, the candidate's edition taken from its or the
file's title (`[Explicit]`, `(Clean)`) or else from the release's own Cover Art Archive front
(the pixels where the two store covers differ); with no signal nothing moves. Within one design
an entry titled Remastered, Expanded, Deluxe, Bonus Track Version or Anniversary ranks below the
original edition's copy, an archive scan whose comment names a sticker, obi or hype sticker ranks
down, and a pre-1970 single's store graphic (its release titled as the song) ranks below the
release's own archive or Discogs image. Apple previews are 600 px, reported with their true size.

**Verified as is.** A Various Artists original (a soundtrack or compilation that was the song's
first release) whose tags already name its Review or rank-1 candidate's release is settled as
`verified_as_is` (setting `full_auto_verify_va_originals`, on): look-alike punctuation (U+2236
for `:`), quotes, case and Vol./Volume are folded, and the date may be one day from the
candidate's original date, or the same year when either has only a year.

**No automatic compilation albums.** The automatic, confident and identity routes (and replayed
automatic approvals) never write or keep a chart, promo or DJ compilation series (the duplicate
carry's compilation series plus Top of the Pops, Jukebox Hits and Dance Mix USA) or a Various
Artists compilation release research did not prove original as the album: the track is
`manual_release_review`, `recovery_classification.reason` `compilation_album_automatic` (with
`compilation_reasons`, `series`, `album`, `kept`). An album change away from such a series while its
generic sleeve would stay embedded is held as `compilation_sleeve_kept`. Setting
`full_auto_hold_compilation_albums` (on).

An automatic single-as-album write needs research's single-only proof (`single_as_album_unproven`;
setting `full_auto_single_album_proof`, on). Such holds are never settled as verified. A reviewer's
approval is written as it stands.

## Deferred album changes and held tracks' covers

**A deferred album change.** When the cover chosen for an album change cannot be fetched, Full
Auto defers the album: an automatic approval writes the confident fields and keeps the
release fields; a manual approval waits whole. The item never reads as if the album were
written:

```json
{"path": "D:\\Music\\...\\Macy Gray - I Try.mp3", "outcome": "applied", "requires_attention": true,
 "album_change_deferred": true, "album_deferred": true, "album_deferred_reason": "cover_unavailable",
 "album_deferred_scope": "album_fields", "album_deferred_fields": ["album", "date", "artwork"],
 "album_deferred_message": "The album change to 'On How Life Is' was deferred because its cover could not be fetched; confident title and artist fields were written, these approved values were not: album, date (proposed.not_written). The album is retried on a later pass.",
 "proposed": {"title": "I Try", "album": "<the compilation album the file keeps>", "...": "...",
              "not_written": {"album": "On How Life Is", "date": "1999",
                              "artwork": {"label": "Reviewed cover", "provider": "coverartarchive"}}}}
```

`album_deferred_scope` is `album_fields` (the confident fields were written) or `track` (a manual
approval: `outcome` `manual_release_review`, nothing written, `recovery_classification.reason`
`album_cover_unavailable` with the same `not_written`; such a hold is never settled as
`verified_as_is`). The result adds `album_change_deferred_count` and `album_change_deferred_paths`
(also in `attention_count`); `batch_completed` adds `album_change_deferred_count`;
`track_completed` adds `album_deferred` and `album_deferred_message`; the event stream adds
`{"event": "album_change_deferred", "path", "reason": "cover_unavailable", "scope",
"not_written", "requires_attention": true, "message"}`.

**A held track's reviewed cover.** A track that ends held (`manual_release_review`,
`verified_as_is`, `kept_source_version`, `provider_retry_queued`, ...) with an `artwork_choices`
cover gets that cover through the `artwork.embed` path, scope exact, before its hold is settled;
its tags, name and outcome stay ([the rules](../business-logic/safety-gates.md#held-track-covers-0765)):

```json
{"path": "D:\\Music\\...\\Railroad Earth - Mighty River.mp3", "outcome": "manual_release_review",
 "artwork_embedded": true, "artwork_embedded_on_hold": true,
 "artwork_embedded_on_hold_outcome": "manual_release_review",
 "artwork_operation_ids": ["..."], "metadata_operation_id": null, "filename_operation_id": null}
```

Excluded holds report `"artwork_choice_not_applied_reason": "track_held_excluded"` and
`"artwork_on_hold_exclusion"` (`source_recovery_required`, `write_refused`,
`recovery_capacity_required`, `release_preserved`, `cover_unavailable`, `source_unavailable`,
`source_changed`, `no_review_candidate`; only with `full_auto_cover_only_without_candidate` off, see
[covers without a candidate](#covers-without-a-candidate-and-values-discovery)). The result adds
`artwork_embedded_on_hold_count` and `artwork_embedded_on_hold_paths`; `batch_completed` adds the
count, `track_completed` adds `artwork_embedded_on_hold`; the event stream adds
`{"event": "artwork_embedded_on_hold", "path", "outcome", "artwork_operation_ids", "provider", "message"}`.
Plex receives only the cover. Setting `full_auto_reviewed_cover_on_held_tracks` (on;
`settings.update` on every interface); a preview with `artwork_choices` binds it under
`preview.settings`.

**Reviewer covers of an Apple-proven album.** For an `independent-original-album` candidate (an
album proven through one Apple collection), discovery offers only that collection's cover, and a
discovered cover of another provider is still refused. A reviewer image (`artwork.embed`
`image_path` / `image_url`) and every Full Auto `artwork_choices` entry are embedded; the plan
stays bound to the verified collection, so a Review candidate that changes before execution
refuses it.

**A stale rendition.** When a reviewed `sha256` does not match the first download, the address is
evicted from the image memory cache and downloaded once more, uncached; the preview reports
`"reviewed_image_refetched": true` and the Full Auto item `"artwork_reviewed_image_refetched":
true`. Fresh bytes that still do not match are refused as before (`reviewed_image_mismatch`, "...
also after a fresh, uncached download ..."). A Cover Art Archive original that answers HTTP 5xx,
is gone or cannot be reached tries its thumbnails, with a reviewed `sha256` the pinned one first.

**A cover already embedded.** A reviewed cover whose embedded payload is the file's front cover
byte for byte is not written: `"artwork_choice_already_embedded": true`,
`"artwork_choice_payload_sha256"`, `proposed.artwork.already_embedded`; the result's
`artwork_choice_already_embedded_count`; the event `artwork_choice_already_embedded`. It is the
choice applied (no attention, no `artwork_choice_not_applied`).

**Linked Discogs releases.** `artwork.discover` and `artwork.discover_many` take
`include_linked_discogs` (true/false; omitted: the setting `artwork_include_linked_discogs`, off):
the Discogs releases the exact MusicBrainz releases link are always asked for their images, not
only when fewer than three covers were found. The discovery reports `"include_linked_discogs"`.

| Interface | Discovery | Full Auto |
|---|---|---|
| HTTP | `POST /v1/artwork/discover` (`include_linked_discogs` in `ArtworkRequest`), `/v1/operations/artwork.discover_many` | `POST /v1/library/full-auto/execute` |
| MCP | `artwork_discover(path, candidate_id, include_linked_discogs)` | `library_full_auto_execute` |
| CLI | `automation call artwork.discover --input-file discover.json` (`{"path": ..., "candidate_id": ..., "include_linked_discogs": true}`) | `automation call library.full_auto.execute` |

<a id="covers-0770"></a>
## Covers without a candidate and values discovery

A reviewed cover must be writable without a Review candidate, a values row must get its own
discovery, label-only and store-graphic holds must reach Discogs, and a compilation's sleeve as
folder art must not keep a written album's poster wrong. Business rules and settings:
[covers without a candidate](../business-logic/safety-gates.md#cover-only-0770),
[Discogs for singles](../business-logic/artwork-and-covers.md#singles-discogs-0770),
[values discovery](../business-logic/artwork-and-covers.md#values-discovery-0770),
[compilation sleeves](../business-logic/artwork-and-covers.md#compilation-sleeves-0770).

**The cover-only write.** `artwork.cover_only.preview` takes `path` and one cover:

- a reviewer `image_path` (with an optional `sha256`) or `image_url` (on the Cover Art Archive,
  Apple, Deezer or Discogs image hosts; `provider_key`, `sha256` and `perceptual_hash` optional);
- the `sha256` alone of a cover the reviewed-cover store keeps (answered without a download);
- or a discovered `provider_key` and `image_id` (with its reviewed `image_url` and `sha256` as the
  last resort) that a discovery of this unchanged file offered, else one of `reviewer_values` run
  now.

`scope` is `exact` (default; only the file) or `cohort` (the files whose tags name the file's album
and album artist; never a reviewer's album the tags do not name yet, a compilation-like title or a
catalog number).

Pass `paths` to narrow the preview to an exact selection within the authorized scope. The
selection cannot add an unrelated track. The anchor's bytes remain bound even if the selection
omits it. `preserve_capped_original` overrides the full-size Folder image setting for this
write. `artwork_folder_image_format` chooses the original JPEG or PNG bytes by default, with
an Always JPEG option for equipment that expects Folder.jpg.

`companion_copy_paths` names one inventoried track in each optional destination folder, up to
32 folders of the verified same album. The preview lists the exact new Folder, back or disc
image paths. The destination tracks keep their embedded covers. Copy shared album images must
be enabled. The writer rechecks the destination's exact track identity and refuses a collision.
`artwork.undo` restores the original cover and verifies each created image before removing it.

A readable MP3 can receive its first cover even if it has no tags. An empty or unreadable
track appears in `skipped_covers` with its `path`, `reason` of `unreadable` and a `message`.
Review these entries in the preview result before confirming the remaining tracks. If BeatNeat
cannot verify the bytes of the anchor at `path`, choose a readable anchor and preview again.

By default the preview skips an exact embedded match and keeps a cover with more pixels
than the planned embedded image. `cover_write_skip_identical` and
`cover_write_keep_larger_existing` control these defaults. To include larger covers in one
preview, pass `replace_larger_existing: true`. This prepares a new confirmation.
The Cover field policy can also keep a track out, with the reason in `skipped_covers`. A
reviewed cover counts as strong evidence. If the policy changes, execution checks it again
before media writes begin.

The preview is the `artwork.embed.preview` document with `candidate_id` null and `cover_only`,
`context_id` (`cover-only:` and a digest of the cover), `cover_source` (`reviewer_image`,
`reviewed_cover_store`, `values_discovery`, `remembered_discovery`, `album_sibling_discovery`,
`fresh_values_discovery`, `reviewed_url`), `reviewer_values` and `warning`. It includes
`embedded_width` and `embedded_height` after the size cap, `skipped_covers`, any
`source_trim_paths`, and planned `companion_images`. If all tracks are skipped, there is no
`confirmation_id`.
`artwork.cover_only.execute` takes `path`, `confirmation_id` and `synchronize_plex` (default true)
and returns the artwork receipts with `cover_only`, `context_id` and `undo` (`artwork.undo`
operation IDs). A previewed final-frame trim runs in the artwork staging copy. The write reports
the trim in `source_repairs` with the same artwork operation ID. Its full-file backup is kept
and `artwork.undo` reverses the cover and trim together. An `artwork.embed` confirmation is never
accepted here, nor the reverse.

**Cover writes for several albums.** Prepare each album with `artwork.cover_only.preview`,
then submit `artwork.cover_only_batch.execute` with an ordered `albums` list. Each album
names its preview's `path` and `confirmation_id`. The run reports progress and gives the
artwork receipts for Undo.

`synchronize_plex` decides about the posters in Plex. Leave it out to follow the update mode in
Settings. True updates them also when that mode is Manual, and false never does. `plex_posters` in
the result counts the albums whose poster is `updated`, `not_in_plex` or still `open`, with the
first `reason`. `artwork.undo` does not change Plex.

Pause and Cancel wait for the current album to finish. Continue
uses the original remaining plans while the originating service holds them. If that service
exits, check Activity for writes that finished and preview the remaining tracks again.

| Interface | Preview | Execute |
|---|---|---|
| HTTP | `POST /v1/artwork/cover-only/preview` | `POST /v1/artwork/cover-only/execute` |
| MCP | `artwork_cover_only_preview` | `artwork_cover_only_execute` |
| CLI | `automation runs submit artwork.cover_only.preview` | `automation runs submit artwork.cover_only.execute` or `artwork.cover_only_batch.execute` |
| Desktop | Tools > **Write a cover**, or open it with the selection in Library, Review or Albums. Compare the covers, then **Preview**. | **Write…**, then **Undo…** (`artwork.undo`) |

`automation runs submit` sends both preview and batch execution to the same running API
server. The preview's `result.confirmation_id` is the value that goes in each album's batch
entry. [Terminal calls](servers-clients-and-runs.md#terminal-calls) also send both steps
to the local API server that holds writing. Without that server, separate terminal commands
cannot share held cover confirmations.

```sh
beatneat automation runs submit artwork.cover_only.preview --input-file album.json --wait 120
beatneat automation runs submit artwork.cover_only_batch.execute --input-file albums.json --wait 120
```

Full Auto writes a held track's reviewed cover the same way when the track has no current Review
candidate (setting `full_auto_cover_only_without_candidate`, on; bound by a preview with
`artwork_choices`; item `artwork_cover_only_without_candidate`), and so does
`artwork.cover_retries.execute` (items add `cover_only`).

**Values discovery.** `artwork.discover` takes `reviewer_values` (`{"album", "album_artist"?,
"artist"?, "title"?, "date"?}`; YYYY, YYYY-MM or YYYY-MM-DD) instead of `candidate_id`:

```json
{"path": "D:\\Music\\...\\Sandy Posey - I Take It Back.mp3",
 "reviewer_values": {"album": "I Take It Back", "album_artist": "Sandy Posey", "date": "1967"}}
```

The reviewer's album is searched as for a `manual-values` candidate; the result adds
`context_id` and `reviewer_values` (with the file's artist and title filled in). The offered covers
are remembered for the file, so Full Auto's `artwork_choices` (`artwork_choice_source`
`values_discovery`) and `artwork.cover_only` find the chosen image. `artwork.discover_many` items
may name `reviewer_values` instead of `candidate_id` (never both).

**Discogs for singles.** A single, an EP or a release before 1970 always asks its linked Discogs
releases (setting `artwork_linked_discogs_for_singles`, on; an explicit
`include_linked_discogs: false` asks them only when fewer than three covers were found) and a
single's or EP's own 7-inch, 10-inch, 45 and 78 rpm releases are searched on Discogs (setting
`artwork_discogs_single_search`, on; with the Discogs catalog and its token). Discoveries add
`linked_discogs_reason` (`single`, `ep`, `pre_1970`, `requested`, `few_covers` or null) and each
candidate `non_original` (`store_graphic` for a store's image of such a release whose design no
release image shows; it is still offered).

**Compilation sleeves and a second poster check.** After a Full Auto batch moved a folder's tracks
off a compilation (a chart/promo series or a Various Artists album) no track of it still names, its
folder images that show no album of the folder go to managed recovery (setting
`full_auto_quarantine_compilation_folder_art`, on; bound by every preview). The result adds
`folder_art_quarantine` (`status`, `moved_count`, `folder_count`, `folders`, `moved_folders`, `undo`
= `library.folder_art.restore` with the batch id) and the event stream `folder_art_quarantined`;
those albums join the delayed poster check, which runs a second time one delay later (setting
`plex_second_poster_recheck`, on; `plex_delayed_artwork_recheck.second_recheck`).

## Representative covers and the preferred cover size

**Finding representative covers.** `artwork.discover_representative` takes `path` and/or
`reviewer_values` (`title`, `artist`, `album`, `album_artist`, `date`, each optional, one of the
first four at least; the file's tags fill what is not named) and an optional `kinds` subset
(`artist_album`, `artist_photo`, `keyword_image`, `generated_text_cover`, `show_poster`). The result:

| Field | Meaning |
|---|---|
| `representative` | Always true: these are stand-ins, never the release's original front |
| `context_id` | `representative:` and a digest of the texts; with `path` the discovery is remembered for the unchanged file under it (12 hours) |
| `values`, `act` | The texts searched; the performing act (never "Various Artists") |
| `keywords` | `queries`, `themes`, `places`, `words` the Commons search used |
| `kinds`, `kind_counts` | The kinds searched in order (`representative_cover_kinds`, then the generated cover when `representative_cover_generated` is on) |
| `candidates` | Ranked nearest first; each has `rank`, `representative_kind`, `kind_label`, `source` (`deezer`, `musicbrainz`, `wikidata`, `discogs`, `wikimedia`, `generated`), `provider_key`, `image_id`, `image_url`, `provider_url`, `title`, `year`, `reason`, `query`, `license` (`name`, `class`, `url`, `author`, `attribution_required`, `restrictions`; Commons images), `attribution`, `generated`, `carries_song`, `same_title`, `width`, `height`, `short_side`, `below_preferred_size`, `sha256`, `perceptual_hash`, `pin_target` (with `representative` and `representative_kind`) and `preview_is_thumbnail` |
| `source_outcomes` | What each source answered (`succeeded`, `no_match`, `failed`), or `away`: Deezer has refused every request for 7 days, so the search isn't `incomplete` because of it |
| `preferred_minimum`, `license_filter`, `full_auto_representative_covers`, `pin_guidance` | The settings applied and how to pin |

**Pinning one.** Pin a candidate's `pin_target` (`provider_key` and `image_id` while the
discovery is remembered; `image_url` and `sha256` with `representative_kind` durably) in
`artwork.cover_only.preview`, Full Auto's `artwork_choices`, a cover decision or a tranche cover
pin. Full Auto embeds a pinned representative cover unless `full_auto_representative_covers` is
`never` (then `artwork_choice_not_applied_reason` `provider_not_allowed`); it picks one itself
only under `automatic_when_none` (item `artwork_representative_automatic`). Previews and writes
of a marked cover report `cover_marker`, `representative` and `representative_kind`; Full Auto
items report `artwork_representative`.

**Show posters.** With `artwork_show_posters_enabled` and online lookups on, pass the artist and a
full date-and-venue album title, such as `2004-02-29 Example Hall`. A Commons poster needs a
compatible licence and the exact act, venue and full date in its title or description.
An additional full date or another identified act in the results can make the evidence ambiguous.
The poster ranks before the act's nearest album cover, followed by the other enabled cover
kinds. The response includes the licence and its URL, attribution and the Commons source page.
Call `artwork.discover_representative` with the library path to remember the candidate, then send
that candidate's `pin_target` to `artwork.cover_only.preview`. A poster has to be offered for that
unchanged file. Its viewed image goes into the exact Preview with `show_poster_credit`. Preview
refuses a poster that would require conversion for the target file. A fresh
search supplies the evidence again if the discovery expires. The confirmed cover write and Undo
follow the ordinary cover transaction. The same preview accepts a user-chosen file or approved
HTTPS address as a cover.

**The cover-upgrade path.** `artwork.cover_upgrades.list` (`paths`, `limit` 1-2,000, default
500) lists each file whose newest committed, not undone cover write the journal marks: `path`,
`operation_id`, `committed_at`, `reason` (`representative`, `below_preferred_size` or
`representative_below_preferred_size`), `representative_kind`, `below_preferred_size`,
`allow_small`, `provider_key`, `image_url`, `payload_sha256`, `still_embedded` and the file's
tags. `artwork.cover_upgrades.check` (`paths`, `limit` 1-64, default 32) searches each
still-embedded file's album again (the `artwork.discover` values discovery, remembered for the
file) and returns per file `original_found` (`best`, `originals`, `how_to_write`), `none_found`,
`skipped` (`cover_replaced`, `no_album_to_search`, `not_in_inventory`) or `error`; nothing is
written.

**The preferred cover size.** A reviewed cover's writer takes the largest rendition of the same
image first (`larger_rendition_url` in the preview and write: Cover Art Archive thumbnails to the
original, Apple 600 to 3,000 px, Deezer 250/500 to 1,000 px; the same picture by its perceptual
hash). A cover still under `reviewed_cover_min_pixels` follows `reviewed_cover_below_minimum`:

| Choice | Result |
|---|---|
| `allow_when_no_larger` (default) | Embedded when no larger acceptable front was offered for the file, or the pin says `allow_small: true`: the preview, the write and Full Auto's item report `cover_below_preferred_size` (`width`, `height`, `preferred_minimum`, `allow_small`; informational, no attention) and the journal marks the cover. Refused otherwise: `reviewed_cover_too_small`, naming the larger covers |
| `refuse` | Refused under the minimum |
| `always_allow` | Embedded and marked |

`artwork.discover`'s `pin_target` adds `below_preferred_size`; the Full Auto preview's
`reviewed_cover_store` items add `cover_below_preferred_size` for a small pin it stored.

## Representative covers: keywords and same-name acts

**Representative covers.** `artwork.discover_representative` takes `keywords` (1-4 texts that
replace the keyword-image search's words; else the setting
`representative_cover_keyword_overrides`, "source = keywords" pairs such as `Budweiser = Budweiser
neon sign`) and `content_class` (else the file's class by its names). Under
`representative_cover_same_name_acts` = `disambiguate` several Deezer acts of one name, or a show,
film or brand, need releases sharing the track's words or naming the act, else Deezer reports
`same_name_act_rejected` (a clip of "Caddyshack" is never represented by a DJ called Caddyshack).
The result adds `content_class` and `keywords_searched`.

## Reviewed-cover size and re-review holds

**Reviewed covers under a minimum size.** A reviewed cover (Full Auto's `artwork_choices` on a
written or held track, a cover retry, `artwork.cover_only`) smaller than `reviewed_cover_min_pixels`
(default 300) on its short side is refused: Full Auto's item reports
`artwork_choice_not_applied_reason` `reviewed_cover_too_small` and
`artwork_reviewed_cover_too_small` (`width`, `height`, `minimum`), requires attention and leaves
no cover retry; `artwork.cover_only.preview` raises an error starting `reviewed_cover_too_small:`;
the Full Auto preview's `reviewed_cover_store` items report it for each pin it fetches.

**Discogs thumbnails.** Discogs names two renditions of each image, `uri` (full size) and `uri150`
(150 x 150, JPEG quality 40), signed differently but showing the same stored image. With
`reviewed_cover_discogs_full_size` (default on) a reviewed Discogs thumbnail URL is replaced by
the full image of the same stored image that a discovery offered (`artwork_choice_source`
`discogs_full_size`; the thumbnail's SHA-256 does not bind). `artwork.discover` adds to each
candidate:

| Field | Meaning |
|---|---|
| `pin_target` | What to pin: `provider_key`, `image_id`, `image_url`, `full_size`, `sha256`, `perceptual_hash`, `short_side`, `below_reviewed_cover_minimum`. The preview viewed is the target when it is the image itself or a rendition of it that is no thumbnail (a Cover Art Archive 500 or 1200 rendition; at least `reviewed_cover_min_pixels`), with its SHA-256 and perceptual hash; otherwise the full-size `image_url` without a SHA-256. Always a `perceptual_hash`, with `perceptual_hash_of` (`image`, or `preview_thumbnail`: the thumbnail's, which matches the full image within the tolerance) |
| `perceptual_hash`, `preview_sha256` | The perceptual hash and the SHA-256 of the bytes the tool itself fetched for the preview; pin both |
| `preview_is_thumbnail` | The preview downloaded to look at is a smaller rendition, not the cover |
| `preview_note` | Says so in words (only then) |

and the result's `pin_guidance`.

**A Discogs pin as the reviewer downloaded it.** Discogs' image proxy serves one signed URL as other
bytes by the request's Accept header (a browser gets WebP, the tool JPEG), so a reviewer's SHA-256
may never match the tool's download. With `reviewed_cover_discogs_same_url` (default on), when the
tool's download of a reviewed Discogs URL differs from the pin, the same signed URL is fetched again
with a browser's and other common Accept headers; when one of them returns exactly the reviewed
bytes and the tool's download is the same picture (perceptual hashes within 8 bits), the pin is
accepted (`discogs_same_url_variant`): in `artwork.cover_only`, Full Auto's `artwork_choices` (a
tranche's cover pins) and the preview's reviewed-cover prefetch. Only the same URL is asked; any
other URL, or another picture, is refused.

**The held-row re-review's holds.** Every automatic approval (all routes; a replayed or refreshed
automatic approval too) is held, outcome `manual_release_review`, for:

| Reason | When | Setting |
|---|---|---|
| `placeholder_title` | the file's or the proposal's title is a placeholder ("Track01", "Untitled") and the fingerprint does not name the recording | `full_auto_placeholder_title` (`review`, `allow`) |
| `header_duration_unreliable` | the approval writes the album and date and the file's header duration disagrees with its decoded audio (`header_seconds`, `decoded_seconds`) | `full_auto_unreliable_header_duration` (`review`, `decoded`) |
| `proposal_names_another_act` (`identity_conflict` `filename_act and song`) | a file name of three or more parts, none naming the proposal's act or song | `full_auto_identity_mismatch` |

and the catalog route is not taken for a proposal research marked as not a recording the
fingerprint names (unless its identity came from an edit's own recording): the track takes the
identity route or is held (`full_auto_fingerprint_disagrees_release`: `review`, `allow`).

## Re-encoded and unavailable reviewed covers; generated covers

A provider (Deezer, Apple) may serve the same picture in other bytes on a later fetch, a pinned
Cover Art Archive rendition (such as `...-1200.jpg`) may answer HTTP 500 while the same image's
`-500.jpg` and original answer, and reviewers need to look at a generated text cover
(`mp3gen:text-cover/v1/...`), which only the writer draws.

| Interface | Change |
|---|---|
| Every reviewed-cover write (Full Auto `artwork_choices`, a tranche's cover pins, a held track's cover, `artwork.cover_retries.execute`, `artwork.cover_only.*`, `artwork.embed.*` with a reviewer URL, the Full Auto preview's `reviewed_cover_store` prefetch) | New `reviewed_cover_match` values: `perceptual_reencoded` (a download in other bytes that is the pinned picture by the tool's own record of the pinned bytes: same size, difference hash within 4 bits, 32 x 32 grey sample within 6 levels) and `caa_rendition_fallback` (a failing pinned Cover Art Archive rendition replaced by the same image's original, then its other sizes, checked against the pin's perceptual references). New `reviewed_cover_evidence` on the preview (Full Auto item `artwork_reviewed_cover_evidence`, a held cover's and a cover retry's result, a tranche item's `full_auto`, the prefetch item's `evidence`): `match`; for a perceptual match `reference` (`held_preview`, `reviewed_cover_store`, `viewed_perceptual_hash`, `discovery_preview`, `decision_record`, `cover_retry_record`), `distance`, `tolerance` (and `grey_difference`, `grey_tolerance`, `width`, `height` for `perceptual_reencoded`); for a fallback `pinned_url`, `failure` (`HTTP 500`, `HTTP 404`, `transport failure`, `not a usable image`), `url`, `verified_by` (`sha256`, `perceptual_hash`) and `tried` (each rendition and its outcome). The artwork journal's events carry `reviewed_cover_evidence` for these two matches (Full Auto then writes the cover by its own artwork transaction) |
| `review.decisions.record` (kind `cover`, `image_url` and `sha256`) | The decision keeps `cover_reference` (`source`, `perceptual_hash`, `width`, `height`, `grey`): the fingerprint of the pinned bytes when the process knows them (a preview `artwork.discover` or `artwork.discover_representative` showed in the last 12 hours, the reviewed-cover store's exact copy); Full Auto checks a re-encoded download against it after a restart. The cover is kept as the reviewer named it |
| `artwork.cover_retries.preview` | Items name `failed_renditions` (the pinned rendition's recorded failure) and `rendition_order` (the order the retry fetches: after a failure the other renditions first, the pinned URL last). The confirmation binds the two new settings |
| `artwork.generated.render` (read-only) | Arguments `url` (a canonical `mp3gen:text-cover/v1/...` address) or `spec` (`album`, `artist`, `year`), `output_path` (absolute `.png`, folder must exist, no link), `replace_existing` (default false), `include_data` (default true). Result: `url`, `spec`, `provider_key` `generated`, `image_id`, `representative` true, `representative_kind` `generated_text_cover`, `content_type` `image/png`, `width`, `height`, `drawn_size`, `byte_count`, `sha256`, `perceptual_hash`, `embedded` (`content_type`, `width`, `height`, `byte_count`, `sha256`, `maximum_dimension`, `same_bytes`), `pin_target`, `png_base64`, `output_path` when saved, `media_changed` false. A URL that is no `mp3gen:` address, a malformed or non-canonical one, or both or neither of `url` and `spec` is refused (`ValueError`, HTTP 400) |
| `settings.get` / `settings.update` | `reviewed_cover_reencoded_pin` (`perceptual_match` · `exact_bytes`) and `reviewed_cover_caa_rendition_fallback` (`other_renditions` · `pinned_url_only`) |

Terminal example (PowerShell: put the JSON in a file and pass `--input-file`):

```text
beatneat automation call artwork.generated.render --input "{\"spec\": {\"album\": \"Hell Bent for Leather\", \"artist\": \"Frankie Laine\", \"year\": \"1961\"}, \"include_data\": false}"
```

## Pins with empty fields, and a candidate's Discogs sources

**Null pin fields.** In `artwork_choices` (Full Auto, the planned batches, tranche covers, held
covers) a null `image_id`, `image_url`, `sha256` or `perceptual_hash` counts as absent:
`{"provider_key": "coverartarchive", "image_id": null, "image_url": ..., "sha256": ..., "perceptual_hash": ...}`
is a URL pin. A pin without any image is refused naming the null. `artwork.cover_only` already took
a null `image_id`.

**A candidate's Discogs sources.** `artwork.discover` / `artwork.discover_many` with a candidate
(and the desktop's Review artwork search) ask the linked Discogs releases whatever the cover count
(`linked_discogs_reason` `candidate_discogs`), the Discogs album masters of the candidate's album
(another act's left out) and the single search for a release before 1970, unless
`artwork_candidate_discogs_sources` is `never`; with `always` research and Full Auto's own
discoveries ask them too. With `artwork_a_side_album_search` (on) an "A-Side / B-Side" release is
searched by its A-side too (a single search and an album-master search), in candidate and
`reviewer_values` discoveries; the source outcomes name it.

## Presenter titles, shorter credits and Various Artists masters

**Presenter titles, shorter credits and Various Artists masters**. A
presenter's prefix is no part of an album's title: a `reviewer_values` discovery whose Apple or
Deezer search finds nothing for "P. Diddy & Bad Boy Records Present… We Invented the Remix" asks
for "We Invented the Remix" too (one more bounded search per catalog), and so do the MusicBrainz
title-only query and the Discogs album masters. Another act's album stays out, but an album
credited to the act by the researched candidate's comparison is kept (Deezer's "Diddy" for "P.
Diddy"). With `artwork_discogs_various_artists_master` `same_year` (default) a Discogs album
master credited to Various Artists, titled as the album and first released in its year, is the
album's cover, and the album is also searched on Discogs as free text when the artist search keeps
no master (Baz Luhrmann's "Something for Everybody", master 278046); `another_act` keeps its own
requests and offers.

<a id="folder-artwork-in-mixed-album-folders-0743"></a>
## Folder artwork in mixed-album folders

Plex's local media assets show a folder image named for album art (`cover`, `folder`, `front`,
`album`, `albumart`, `poster`, `thumb`, `default` with `.jpg/.jpeg/.png/.tbn`) as the poster of
every album with tracks in that folder, and Windows Media Player leaves `AlbumArtSmall.jpg` and
`AlbumArt_{GUID}_Large.jpg`/`_Small.jpg` beside the tracks it rips or syncs. In a mixed-album folder
one album's cover becomes every album's poster (for example every album of a `D:\Music\Club Style`
folder showing the one album whose cover is the folder's `Folder.jpg`).

**Audit (read-only).** `library.folder_art.audit` takes exact folders or files as `paths` (each file
stands for its folder), recursive `roots`, or neither for the whole library (saved roots and the
Plex Windows root). Optional: `excluded_roots`, `classification` (`all`, `mixed_album`,
`single_album`, `eligible`), `limit` (1-5,000), `offset`. Each item names the folder,
`classification`, `manual_lane`, `eligible_for_quarantine`, `skip_reason` (`manual_lane`,
`single_album_folder`, `no_album_tags`, `no_audio_tracks`), the `art_files` (name, kind
`plex_poster`/`plex_background`/ `wmp_album_art`, size, mtime, Windows attributes), the track counts
(`inventoried_track_count`, `tag_fallback_track_count`: tracks whose inventory row is not current
are read from the file; `unread_track_count` and `untitled_track_count`), `album_count`, `album_title_count`, `albums_without_embedded_cover` and the
`albums`. `summary` counts folders, mixed folders, eligible folders and images by kind.

What the audit could not check is counted too:

- `errors` names up to 100 folders with `reason`: `unreadable` (it could not be listed) or
  `unreachable` (a saved library folder that is away). `error_count` counts them all.
- `folders_not_scanned` counts the known folders that a `truncated` walk did not get to.
- `total` counts all folders of the `classification`. Read the next ones with `offset`.
- `left_open` covers all folders of the audit, whatever `classification` lists. `unread` folders
  have no answer, `unsolved` ones are not right and can't be put right here. The audit reads no
  pictures, so `covers_not_compared` counts the folders that are right only as far as the tags say.

An empty `items` list means "nothing to do" only when these counts are 0.

A folder is mixed when its tracks carry two or more album titles (case, punctuation, bracketed
qualifiers and disc numbers ignored). A single-album folder has one title and keeps its image.
Folder Artwork holds back **Intake folders** (`intake_folders`), additional `excluded_roots`,
and their subfolders. With Intake folders empty, no folder is held back for hand management.

**Quarantine.** `library.folder_art.quarantine.preview` takes all selected `folders` and optional
`excluded_roots`. It returns `confirmation_id`, the `members` (every image with its size and mtime),
the eligible `folders`, `skipped` folders with their reason, `destination_policy`, `recovery_root`,
`recovery_capacity` and `plex_follow_through`. For managed recovery, `recovery_paths` maps each full
source path to its exact destination. `removal_destinations` identifies Windows Recycle Bin items.
Each preview plans a fresh `batch_operation_id` without creating folders or writing a journal entry.
Pass the opaque `confirmation_id` back unchanged. After an upgrade or a completed move, preview again.

`library.folder_art.quarantine.execute` with the same `folders` and the `confirmation_id` re-audits
with the current intake settings. The confirmation must still match before the images move:

- By default, each image is copied to
  `<backup>/folder-art-recovery/<batch>/<operation>/<n>/<name>` and verified by SHA-256 before
  removing the original.
- A local image goes to the Windows Recycle Bin when that destination is selected in Settings.

**The journal.** Each folder is one journaled operation in the recoverable-removal journal
(`duplicate_recovery_events`, kind `library_delete`, `details.artifact = "folder_art"`).
**Activity > All journal entries > Operations** shows it as "Folder Artwork Quarantine", and
`history.list` returns these events apart as `folder_art_recovery`, each event with a
`display_kind`. Every reader finds an operation by id or source path through the indexes of
migration `0060_duplicate_recovery_lookup_indexes`, so no number of folder-art events hides an older
Library Delete receipt from `duplicates.restore` or the recovery check.

The result has `batch_operation_id`, per-folder `operations` with SHA-256 `receipts`, `moved_count`,
`failed_count`, `undo` and `plex_follow_through`.

**Restore.** `library.folder_art.restore` with the batch id (or one folder operation id) restores
every managed-recovery image not restored yet, with its attributes; an occupied name is refused
(`blocked`) and its recovery copy kept; Recycle Bin images are listed under `recycle_bin_paths`.

**Plex repair.** `plex.folder_art.repair.preview` (`folders`) compares the folders' current
inventory tracks with Plex (`plex.compare` with content verification) and plans each Plex album:
`upload_embedded_cover` when the tracks embed covers that agree (the largest is uploaded),
`refresh_album` when the poster is a folder image (in the folder or recorded at quarantine) and the
tracks embed no cover, otherwise no action with a status (`already_correct`, `needs_cover`,
`folder_art_still_in_folder`, `inconsistent_embedded_covers`, `poster_unreadable`).
`plex.folder_art.repair.execute` with the plan's `confirmation_id` uploads and refreshes, then reads
each album's poster again (bounded polls) and reports `uploaded_verified`, `refreshed_no_poster`,
`refreshed_other_poster` (both need a cover), `still_folder_art` or `failed`, with `needs_cover`.
It records a Plex History event and never changes media.

**`plex.compare`.** With content verification (the default), an item whose Plex poster matches a
folder image of its mixed-album folder is `artwork_content_status: "folder_art_override"` with a
`folder_art_override` object (folder, image, kind, distance, manual lane) and `needs_cover` (true
when the file embeds no cover). A file with its own embedded cover still gets the `artwork`
difference that `plex.sync` uploads. The result adds `folder_art_attention`,
`folder_art_override_count` and `folder_art_performance`. The delayed poster re-check of Full Auto
re-uploads over `folder_art_override` like over `different_image` and lists files without a cover as
`needs_cover_paths`.

**Notices.** `plex.sync.execute` and `library.full_auto.execute` add `folder_art_attention`
(`folder_count`, `track_count`, `folders`, `action`, `message`) for synchronized or written tracks
in mixed-album folders with folder art; Full Auto also emits a `folder_art_attention` event. Other
folder art is quarantined only on request; Full Auto moves a compilation's sleeve on its own
([compilation sleeves](#covers-without-a-candidate-and-values-discovery)).

| Interface | Audit | Quarantine | Undo | Plex repair |
|---|---|---|---|---|
| HTTP | `POST /v1/library/folder-art/audit` | `POST /v1/library/folder-art/quarantine/preview`, `.../execute` | `POST /v1/library/folder-art/restore` | `POST /v1/plex/folder-art/repair/preview`, `.../execute` |
| MCP | `library_folder_art_audit` | `library_folder_art_quarantine_preview`, `library_folder_art_quarantine_execute` | `library_folder_art_restore` | `plex_folder_art_repair_preview`, `plex_folder_art_repair_execute` |
| CLI | `automation call library.folder_art.audit` | `automation call library.folder_art.quarantine.preview` / `.execute` | `automation call library.folder_art.restore` | `automation call plex.folder_art.repair.preview` / `.execute` |

```powershell
uv run beatneat automation call library.folder_art.audit --input '{"paths": ["D:\\Music\\Main Library\\Club Style"]}'
uv run beatneat automation call library.folder_art.quarantine.preview --input '{"folders": ["D:\\Music\\Main Library\\Club Style"]}'
uv run beatneat automation call library.folder_art.quarantine.execute --input-file quarantine-execute.json
uv run beatneat automation call plex.folder_art.repair.preview --input '{"folders": ["D:\\Music\\Main Library\\Club Style"]}'
uv run beatneat automation call library.folder_art.restore --input '{"operation_id": "<batch_operation_id>"}'
```

## Cover facts

The Albums view flags an album whose cover is small, or whose tracks embed different pictures,
from each track's **cover facts**: its embedded picture's width and height (from the image
header), bytes, type, the SHA-256 of its bytes and its 64-bit difference hash, stored per
inventory record with the file's size and modification time they were read from. A file that
changed since is read again; nothing else is.

- **Reading them.** `library.cover_facts.read` reads every Library track (the saved roots,
  available, not hidden) whose current file has no facts: only its tag picture (the front cover,
  else the first), never the audio, and no file changes. `paths` limits it to named Library files,
  `reread` reads them even when current, `include_unreadable` reads again the ones whose tag or
  picture did not read, `limit` bounds it, `workers` (1-4) overrides `cover_facts_read_workers`,
  `count_only` only counts. Each chunk of 32 files is stored in one short transaction, so a stop
  keeps what was read. A file that changes while it is read, or whose volume does not answer, is
  not stored (`changed_during_read`, `unavailable`) and waits for the next read; a file that changed
  since its scan (`changed_since_scan`) waits for a scan to record the change, because a stored row
  is always the inventory's current file (the store checks it, and a trigger deletes the row when a
  scan or a write changes the record). Between chunks
  the read waits while a media write runs in the same process (`write_waits`).
- **As a run.** `library.cover_facts.start` submits the read as an operation run and answers at
  once (`run.run_id`); a paused read is resumed instead, and while one runs it is returned
  (`already_running`). `operations.runs.pause`, `operations.runs.resume` and `operations.runs.get`
  work on it like on any run (it stops between files; a resume selects the files still missing);
  `library.cover_facts.cancel` cancels every active read. Without a server, a terminal call
  runs it to its end before returning.
- **Status.** `library.cover_facts.status`: `coverage` (`tracks_with_facts` of `tracks_in_scope`,
  `last_read_at` in UTC), the stored rows by status and source, `running`, `paused`, the active
  runs with their progress, the last finished run and the `workers` a read uses.
- **Scans.** With `cover_facts_at_scan` = `record` (default) a scan records the facts of the MP3s
  it inspects from the tag it loads anyway (`source` `scan`), and "no picture" for any file
  without one; FLAC, M4A and other files' pictures wait for the read.
- **Albums.** `library.cover_facts.summary` groups the Library's albums as `library.albums.list`
  does (album artist, else artist, and album title, without case) and compares each album's
  covered tracks: the same SHA-256, or difference hashes within 8 bits, are one picture
  (re-encodes count as one); `mixed` is more than one picture; `short_side` is the shorter side of
  the picture most tracks carry; `small` is a short side under `min_pixels` (default: the Albums
  view's threshold, 300 px). `filter` is `attention` (default: mixed or small), `mixed`, `small`
  or `all`; `limit` and `offset` page the list. A compilation album (album artist Various
  Artists) is not mixed while `mixed_covers_compilations` is `leave` (`mixed_compilations_left_out`
  counts them). Read-only.

| Interface | Read | Start | Status | Cancel | Summary |
|---|---|---|---|---|---|
| HTTP | `POST /v1/library/cover-facts/read` | `POST /v1/library/cover-facts/start` | `GET /v1/library/cover-facts/status` | `POST /v1/library/cover-facts/cancel` | `POST /v1/library/cover-facts/summary` |
| MCP | `library_cover_facts_read` | `library_cover_facts_start` | `library_cover_facts_status` | `library_cover_facts_cancel` | `library_cover_facts_summary` |
| CLI | `automation call library.cover_facts.read` | `automation call library.cover_facts.start` | `automation call library.cover_facts.status` | `automation call library.cover_facts.cancel` | `automation call library.cover_facts.summary` |

```powershell
uv run beatneat automation call library.cover_facts.read --input '{"count_only": true}'
uv run beatneat automation runs submit library.cover_facts.read
uv run beatneat automation call library.cover_facts.status
uv run beatneat automation call library.cover_facts.summary --input '{"filter": "mixed", "limit": 20}'
```

## Use the album's main cover (Mixed covers)

A Mixed covers album's main cover is written to its odd tracks in three steps, as the desktop's
Albums view does:

- **Plan** (`library.albums.mixed_covers.plan`, read-only, the database alone): for the named
  `keys` (album keys from `library.albums.list`) or every Mixed covers album, the main cover (the
  picture most tracks carry, or under `mixed_covers_main_cover` `album_folder` the main folder's;
  its largest rendition in the album's own files and the file it comes from), each odd track
  (`reason`: `different_picture`, `no_picture`, `unreadable_picture`; `protection`: `reviewed`,
  `kept`, `waiting`, `stand_in`, offered unchecked) and the albums left out (`skipped`:
  `compilation`, `not_mixed`, `tie` (only under `mixed_covers_ties` `leave`), `stand_in_only`,
  `no_main_in_folder`, `small`, `nothing_to_write`, `too_many`, `choice_mismatch`), with
  `totals`. A **tie** (two or more pictures carried by the same number of tracks; stand-ins never
  count) is `status` `needs_choice` under `mixed_covers_ties` `ask` (the default) and lists its
  `candidates`: each with the fields of a main cover, the `odd_tracks` it would be written to and
  its `choice` (the picture's SHA-256).
- **Preview** (`library.albums.mixed_covers.preview`, all selected `keys`, optional `choices`): reads
  the main cover's bytes from its file (the SHA-256 must be the facts'), checks each odd track on
  disk (`current`) and, under `mixed_covers_compilations` `leave`, the tracks' compilation flags
  (`compilation_flag`); returns the albums, `recovery_capacity` and a `confirmation_id` (15
  minutes, used once). A tied album named without a choice comes back `needs_choice` and is not
  bound (`needs_choice_keys`); pass the user's pick as `choices` (`{"<album key>": "<a
  candidate's choice>"}`) and preview again. Never pick for the user: show every candidate. Show
  the user every main cover and odd track before executing.
- **Execute** (`library.albums.mixed_covers.execute`): `confirmation_id`, optional `record_ids`
  (default: the offered tracks that are checked), `synchronize_plex`, optional `choices` (must be
  the preview's; a changed pick is refused). Each track is written by the artwork transaction;
  the result's `undo.operation_ids` go to `artwork.undo`.

| Interface | Plan | Preview | Execute |
|---|---|---|---|
| HTTP | `POST /v1/library/albums/mixed-covers/plan` | `POST /v1/library/albums/mixed-covers/preview` | `POST /v1/library/albums/mixed-covers/execute` |
| MCP | `library_albums_mixed_covers_plan` | `library_albums_mixed_covers_preview` | `library_albums_mixed_covers_execute` |
| CLI | `automation call library.albums.mixed_covers.plan` | `automation call library.albums.mixed_covers.preview` | `automation call library.albums.mixed_covers.execute` |

```powershell
uv run beatneat automation call library.albums.mixed_covers.plan --input '{"status": "offered", "limit": 20}'
uv run beatneat automation call library.albums.mixed_covers.preview --input-file preview.json
uv run beatneat automation call library.albums.mixed_covers.execute --input '{"confirmation_id": "..."}'
```

A one-shot terminal call opens its own service, so the preview's confirmation held by one call is
not there for the next: pass the preview's `keys` to the execute as well, and it previews them
again and accepts the confirmation only when nothing changed since.

**[Automation](../automation.md)** · Previous: [Full Auto, batches and tranche jobs](full-auto.md) · Next: [Duplicates](duplicates.md)
