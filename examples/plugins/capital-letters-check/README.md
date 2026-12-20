# Capital Letters Check

An example plugin for BeatNeat, laid out as a template: a **check** that finds titles and
album names written all in capitals or all in small letters and proposes a readable version.

## What it does

- For each track it reads the title and the album name. **It never reads or touches artists.**
- A title or album name written all in capitals ("THE LONG ROAD HOME") or all in small letters
  ("notes from a quiet harbour") gets a proposal of a readable version ("The Long Road Home",
  "Notes from a Quiet Harbour"), with the reason "written all in capital letters". The proposal
  waits in Review; nothing is written until you approve it and Apply.
- It keeps acronyms (BBC), Roman numerals (Part II), abbreviations (S.O.S), words with digits and
  a short list of stylised names ("AC/DC", "iPhone", "eBay") exactly as written, keeps "feat." in
  small letters and the small words of a title ("of", "the") in small letters inside it.
- Text that mixes capitals and small letters, and scripts without capital letters, stay as they
  are.
- When it is unsure (one short word that may be an acronym, Greek or Turkish letters, another
  script whose casing it leaves to you) it sends a finding of level **attention** and proposes
  nothing.

## What it sends where

Nothing leaves the computer: the plugin has no network permission. Its proposals and findings
go to the app, which keeps them in Review and the run's results.

## Permissions, and why

| Permission | Why |
|---|---|
| Read library metadata: tags only | The titles and album names it checks. No file paths. |
| Propose changes to Title | To propose a readable title. |
| Propose changes to Album | To propose a readable album name. |

## Options

- **What to check**: titles and albums (the default), titles only, or albums only.
- **More names to write exactly as listed**: your own stylised names, separated by commas, kept
  exactly as you write them.

## How it is built and checked

The plugin is Python on the SDK in `src/beatneat_plugin` (copied unchanged from the repository's
`examples/plugins/sdk`); the rules are in `src/capital_letters_check/readable.py`. The pinned
componentize-py builds `src/app.py` into the component (`scripts/plugin_examples.py` in the
repository), and `beatneat plugin check` checks the folder, the manifest and the component.

Tests (`tests/`) are tables of about 200 cases on invented titles: capitals and small letters,
apostrophes, "feat.", brackets, accents, acronyms, Roman numerals, listed names, Greek and
Turkish letters left alone, other scripts, and a batch that never touches artists.

## Licence

MIT (`LICENSE.txt`), like the plugin SDK and API.
