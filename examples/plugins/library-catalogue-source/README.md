# Library Catalogue Source

An example plugin for BeatNeat, laid out as a template: a **source** that looks albums up in
the German National Library's catalogue and proposes a release year a track lacks.

## What it does

- It works an album at a time. For each album it asks the catalogue for records of the album's
  title and artist, and keeps those whose title, creator and track count are the album's.
- When exactly one record matches, each track gets evidence about its album, its date and its
  label (supporting or conflicting with what the track holds, shown with the plugin's name and
  never counted as a kind of evidence), and each track **without a date** gets a proposal of
  the record's year. The proposal waits in Review; nothing is written until you approve it and
  Apply.
- When no record or several records match, it says nothing.
- When the catalogue cannot be asked or read (the network permission is not granted, the
  request fails or is refused, the answer is slow, too large, malformed or comes from another
  host), it gives **no evidence**, never a conflict. A "too many requests" answer stops its
  lookups for the rest of the run.
- It remembers the catalogue's answers in its own store for later runs (at most 300 albums).

## What it sends where

- To `services.dnb.de` only, through the app (the plugin has no network of its own): one HTTPS
  request per album, holding the **album's title and its artist's name**. Nothing else about
  your library leaves the computer: no file names, no other tags, no audio.
- The app sends a request only when you granted the network permission, at most 100 a batch and
  paced, and journals any request it refuses with the host's name only.
- The catalogue's metadata is published under CC0 by the German National Library.

## Permissions, and why

| Permission | Why |
|---|---|
| Read library metadata: tags only | The album's title, its artist, the tracks' dates, labels and track counts. No file paths. |
| Network: `services.dnb.de` | To ask the catalogue. It starts unticked: until you tick it, the plugin asks nothing. |
| Propose changes to Date | To propose a release year for a track that has none. |

## Options

- **Remember answers between runs** (on by default): a later run asks the catalogue nothing it
  has already asked. Turn it off to ask afresh.

## How it is built and checked

The plugin is Python on the SDK in `src/beatneat_plugin` (copied unchanged from the repository's
`examples/plugins/sdk`). `src/app.py` is the component's entry point; the pinned componentize-py
builds it (`scripts/plugin_examples.py` in the repository), and `beatneat plugin check` checks
the folder, the manifest and the component.

Tests (`tests/`) use synthetic records on a fake `catalogue.example.test` host. No automated
test contacts the real catalogue. The query's shape is checked against the real service **by
hand** only: install the plugin in developer mode, grant `services.dnb.de`, and run it over an
album whose record you know.

## Licence

MIT (`LICENSE.txt`), like the plugin SDK and API.
