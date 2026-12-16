# Credits Index

An example plugin for BeatNeat, laid out as a template: a **report** of the people and labels
behind the music. It proposes nothing; a report is read-only.

## What it does

- For each composer, producer and label your tracks name it counts the tracks and the albums,
  the artists they worked with, and the first and last year.
- It lists the tracks that name none of them.
- After the run's last batch it sends the table, a page at a time, and **the app writes it** as a
  CSV and a JSON file in the run's folder (the plugin writes no file).
- It keeps its totals in its own store between batches, so a run you pause and continue gives the
  same table as one you never paused, and a batch counted once is never counted twice. When the
  store is full (1 MiB) the index stops growing and its summary says so.

## What it sends where

Nothing leaves the computer: the plugin has no network permission. Its table goes to the app,
which saves it in the plugin folder's run folder.

## Permissions, and why

| Permission | Why |
|---|---|
| Read library metadata: tags only | The composer, producer, label, artist, album and date tags it counts. No file paths. |
| Write reports | So the app saves the table as CSV and JSON. |

## Options

- **List the tracks that name no one** (on by default).
- **Most names listed** (5,000 by default): the names with the most tracks come first.
- **Fewest tracks a name needs** (1 by default).

## How it is built and checked

The plugin is Python on the SDK in `src/beatneat_plugin` (copied unchanged from the repository's
`examples/plugins/sdk`). The pinned componentize-py builds `src/app.py` into the component
(`scripts/plugin_examples.py` in the repository), and `beatneat plugin check` checks the
folder, the manifest and the component.

Tests (`tests/`) index 10,000 synthetic tracks, compare a paused and continued run with an
uninterrupted one, hand a batch twice, and check the row and column limits and a full store.

## Licence

MIT (`LICENSE.txt`), like the plugin SDK and API.
