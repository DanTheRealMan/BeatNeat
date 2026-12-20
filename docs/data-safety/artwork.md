# Artwork

**[Data safety](../data-safety.md)** · Previous: [Audio repairs and conversions](audio-repairs-and-conversions.md) · Next: [Duplicates](duplicates.md)

## Image validation

Before putting a cover in a music file, the app checks that it can read the whole image
safely. For example, if the original is too large, the app can use a smaller version only
when it has already read that version safely and verified that it belongs to the same cover.

- The app checks the stated file type (MIME) against the image's identifying bytes and
  decodes the whole image within limits on width, height and total pixels. It never
  decodes or embeds an oversized original. If no verified version passes, the app skips
  that cover.
- Artwork bytes may be fetched concurrently, while provider validation, embedding and downscaling,
  and perceptual hashing use bounded Pillow decoders and never invoke Qt image decoding. No decoded
  image object crosses worker threads, and only validated bytes or the bounded fingerprint are
  cached.
- Structured artwork for the identified original release is the only artwork Full Auto may embed.
  Contextual current Plex or folder art and broad-web art remain manual-only, which prevents a
  compilation poster from winning on resolution alone.

## Reviewer-chosen covers

A cover may be an image the reviewer names instead of one artwork discovery offered: a local or UNC
JPEG/PNG file (`image_path`) or an HTTPS image URL on the Cover Art Archive, Apple, Deezer or
Discogs image hosts (`image_url`).

- The file is only read, each time in one bounded pass: a regular file, never through a symbolic
  link or reparse point, at most 25 MB, its size and modification time unchanged while it is read.
  It is validated exactly like a provider image (byte signature, complete decode, at most 16,384 px
  a side and 40 megapixels). The image file itself is never moved, written or deleted.
- A URL off those hosts is refused before any request. The provider's existing image client fetches
  it: HTTPS only, the allow-list checked on the request, on every redirect and on the final address,
  address pinning, the image-CDN rate limit, 25 MB, decode. Nothing is sent but the GET of that URL;
  an image file needs no network at all.
- The preview binds the file's path and SHA-256 (or the URL, its final address and the download's
  SHA-256) into the confirmation. Execution writes exactly the rendition the preview prepared and
  refuses when the file no longer holds the bound content (`artwork.embed.execute`, the Full Auto
  single rewrite before its durable intent and the two-step fallback, desktop Embed and bundled
  Apply). Full Auto binds the file's SHA-256 into its `preview_id` and reads the file again at the
  track's write.
- Everything after the plan is the existing artwork transaction: authorization and execution
  snapshot, durable intent, verified backup, staged copy whose embedded cover must be the planned
  bytes, no-replacement promotion, projection, recovery, Undo and the Plex poster follow-up.
- The journal records the provider `reviewer_file` and the file's `file:` URL (the SQLite provenance
  guard admits only a .jpg/.jpeg/.png `file:` URL without credentials, query or fragment for it) and
  the embedded payload's SHA-256.

## Reviewed covers

- A cover is never accepted by its URL alone. The pinned SHA-256, or a fingerprint of the pinned
  bytes the tool itself recorded (a discovery preview, a decision's `cover_reference`, a retry's
  `pin_reference`), decides.
- A write of a re-encoded or fallback cover records `reviewed_cover_evidence` in its artwork
  transaction and keeps the backup, verification, journal and Undo.
- A reviewed download that does not match its SHA-256 is evicted from the in-memory image cache and
  downloaded once more; only bytes that match are embedded, and a failed Cover Art Archive original
  falls back only to thumbnails of the same image under the same SHA-256 check.
- A reviewed cover that is already the embedded one byte for byte is not written again (no
  transaction, no backup).
- A reviewer's cover for an album proven through an Apple collection is bound to that collection
  context, which execution checks again.
- A reviewed Discogs cover pinned to a self-titled album of another edition is refused at write
  time, before anything is embedded (`self_titled_edition`); the file's current cover stays.
- Stored covers (`full_auto_reviewed_cover_resolution`): only the bytes whose SHA-256 is the pin, or
  the stored larger rendition of the same picture (stored under a key derived from the pin), are
  written. The transaction verifies its cover, and the pilot check compares it with the pin.
- Fingerprints in the reviewed-cover store's index are used only while the object keeps the size and
  modification time it was taken at. Otherwise the object is read, its SHA-256 checked against its
  name, decoded and fingerprinted again, and other bytes under the name are never answered. The
  bytes written to a file are still read and checked.
- A tranche verification accepts the decided picture already embedded at another size (its SHA-256,
  perceptual hash or the reviewed-cover store's bytes within the usual pixel tolerance); nothing
  more is written for it.

## Reviewed covers in Full Auto

- Full Auto replaces the cover of a file whose album it keeps only with a cover the reviewer named
  in `artwork_choices` (the same evidence, the reviewed SHA-256 binding, the allowed HTTPS hosts,
  the provider policy and the exact scope as every reviewed cover), through the same artwork or
  single metadata transaction (backup per `backup_strategy`, verification, Undo).
- Without a choice a kept album's cover is never replaced, and a preserved release keeps its cover.
  The kept-row cover rule (`reviewed_cover_replace_on`) can only leave a kept row's current cover in
  place (nothing is written for it), and a changed value is bound into the Full Auto confirmation.
- A reviewed cover Full Auto does not embed is reported on the item (`artwork_choice_not_applied`,
  with its reason) and requires attention; the file's current cover is never removed.
- A track Full Auto holds but whose cover a reviewer chose in `artwork_choices` gets that cover
  through the `artwork.embed` transaction with scope exact (this file only, the reviewed image
  checks, backup per `backup_strategy`, verification, journal, Undo); its tags, name and album are
  not written and its hold stays (`full_auto_reviewed_cover_on_held_tracks`, on by default). It
  never writes a damaged, unreadable or changed source, a file the writer would refuse, a file while
  recovery capacity is exhausted, or a release Full Auto kept whole.
- A Full Auto item whose approved album change was deferred because its cover could not be fetched
  names every approved value that was not written (`proposed.not_written`, `album_deferred`) and
  requires attention, so a result never implies a write that did not happen. A manual approval that
  waits is never replaced by a "Verified correct as is" decision.

> [!WARNING]
> With `database_history` backups a Full Auto cover write has no Undo (its backup is released).
> Review each chosen cover before the run.

## An album's own main cover

*Use the album's main cover* (the Albums view and `library.albums.mixed_covers.*`) writes a
Mixed covers album's main cover to its odd tracks.

- The cover comes from one of the album's own files, never from the network: the largest copy of
  the album's main picture, read from that file's tags with the cover facts' own reader. A
  stand-in cover is never the main cover.
- The plan reads only the database. The preview reads the main cover's bytes and requires the
  SHA-256 its cover facts chose; it requires that file and every odd track to still have the size
  and modification time the inventory holds (a changed track is left out). The confirmation binds
  every main cover's file, size, time and SHA-256, every offered track and the write settings; it
  is held 15 minutes and used once.
- The write reads the main cover's file again and refuses the album unless it still holds the bound
  bytes and every chosen track is as previewed. Each track is then written by the existing artwork
  transaction (provider `local`, the internal `mp3art:` reference of the source file): the
  artwork-only authorization and execution snapshot, durable intent, verified backup, staged copy
  whose embedded cover must be the planned bytes, no-replacement promotion, projection, recovery
  and `artwork.undo`. Tags and file names are never changed.
- Covers a reviewer chose, kept or is waiting to write, and stand-ins, are offered unchecked and
  written only when the user checks them; compilation albums are left out by default.
- **A tie is never broken automatically.** When an album's most common pictures
  are carried by the same number of tracks, the plan and the preview list the tied pictures and
  bind nothing of that album until the user picks one (`mixed_covers_ties` `ask`, the default;
  `leave` leaves such albums alone). A picked picture is checked on disk like any main cover (its
  file, size, time and SHA-256), the confirmation id binds the pick, and an execute whose
  `choices` differ from the preview's is refused. A stand-in never counts as a tied picture, and
  a tied picture under the small-cover size cannot be picked.

## Generated covers

`artwork.generated.render` is read-only for the library and the database. It writes only the `.png`
the caller names: an absolute path, an existing folder, no link, no overwrite without
`replace_existing`, and an atomic write.

## Folder artwork quarantine

`library.folder_art.audit` only lists directories (no links or reparse points are followed), reads
inventory rows and, for tracks whose row is not current, the file's tags; it writes nothing.

A quarantine moves only folder-level images (Plex album-art names and Windows Media Player
`AlbumArt*` files) of folders whose tracks name two or more albums:

- Single-album folders, configured intake folders, explicit `excluded_roots`, their subfolders
  and audio files are kept. The writer checks each image's name and refuses links in its path.
- Each image is bound by path, size and nanosecond mtime in the preview; execution re-audits the
  folders with current intake settings and refuses a changed confirmation.
- A network image is copied to `<backup>/folder-art-recovery/<batch>/<operation>/<n>/<name>` (a new
  directory per image, so names never collide); the copy is verified by SHA-256 and the source
  identity is re-checked before the source is removed. A read-only attribute is cleared only for the
  removal and put back if the removal fails. A local image goes to the Recycle Bin. Permanent
  deletion is never used.
- Every folder is one append-only journal operation (`duplicate_recovery_events`, kind
  `library_delete`, `details.artifact = "folder_art"`) whose STARTED event carries the plan and
  whose terminal event carries the receipts (path, size, mtime, Windows attributes, SHA-256, image
  fingerprint, recovery path). The table refuses any event without a message or a source path.
- Undo of a duplicate removal or Library Delete and the managed-duplicate recovery check find their
  receipt by operation id or source path, never only among the newest events, so a large quarantine
  cannot make an older receipt unrestorable.
- Undo (`library.folder_art.restore`) restores only to a free name: the recovery copy is verified,
  copied to a hidden `.<name>.<id>.restore` staging file, renamed into place, verified again and
  given its recorded attributes. The recovery copy goes only afterwards, and only if a lasting file
  number proves that the restored picture is still there. Otherwise it stays, and the result and
  Activity say where.
- The Plex repair changes Plex posters only (uploads through the item poster route, item refreshes)
  and never media.

**[Data safety](../data-safety.md)** · Previous: [Audio repairs and conversions](audio-repairs-and-conversions.md) · Next: [Duplicates](duplicates.md)
