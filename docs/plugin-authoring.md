# Writing a plugin

This guide is for plugin authors and for the project's reviewer: the templates, the SDK, how a
plugin is built with componentize-py, checked, packed and signed, and the project's reviewer
signing step. What a plugin may do once installed is in [Plugins](plugins.md).

## What a plugin is

A plugin is one WebAssembly component of the plugin world `beatneat:plugin@1.0.0`
(`src/beatneat/assets/plugins/wit/plugin.wit`). It answers `handle(frame)` and may call
`host(frame)`, each one JSON frame: the app sends it tracks in batches, and it may ask the app to
fetch a page from a host it declares, keep a log line, keep a small value or report progress.
Its manifest, `plugin.toml`, names it, its version, the permissions it asks for and its
contributions: a **source** (evidence), a **check** (findings) or a **report** (a table), each
with typed options (true or false, a whole number, one of a list, or short text; never a
secret).

## Start from a template

The repository's `examples/plugins` folder holds three plugins laid out as templates:

| Example | Kind | Shows how to |
|---|---|---|
| `library-catalogue-source` | source | ask for one album per batch (`batch = "album"`), fetch from a declared host, keep answers in the store, send evidence and propose only when sure |
| `capital-letters-check` | check | send findings and proposals, with an option of choices and a text option |
| `credits-index` | report | keep totals across batches in the store, so a paused and continued run gives the same table, and send the table a page at a time after the last batch |

Each has:

- `plugin.toml`: the manifest;
- `README.md` with three sections the check requires: **What it does**, **What it sends where**
  (every network host by name) and **Permissions** (each one, and why);
- `CHANGELOG.md` with an entry for the version, and `LICENSE.txt` (MIT);
- `src/`: `app.py` (the component's entry), the plugin's package and an unchanged copy of the
  SDK in `src/beatneat_plugin`;
- `tests/`: tables of cases on synthetic data only, run with pytest without the app.

## The SDK

An existing signed package keeps its original world, permissions and signature. The host
also accepts `mp3-cleaner:plugin@1.0.0`. The earlier SDK is still in
`examples/plugins/sdk/mp3c_plugin`. To rebuild, use the new SDK and world in a new package
version. Editing an installed manifest would invalidate its signature.

The SDK (`examples/plugins/sdk/beatneat_plugin`, MIT, standard library only) turns the frames into
Python calls:

```python
from beatneat_plugin import Batch, Host, Plugin, Results

PLUGIN = Plugin()


@PLUGIN.check("titles-in-capitals")
def titles(batch: Batch, results: Results, host: Host) -> None:
    for track in batch.tracks:
        title = track.text("title")
        if title.isupper():
            results.propose(track, {"title": title.title()}, "The title is in capital letters.")
```

`batch` carries the run, its place in the run (`index`, `count`), an album batch's album
(`tracks`, `part`, `parts`) and the options. `results` takes proposals, findings, evidence and,
from a `@PLUGIN.finish` handler after the last batch, a report page. `host` fetches, logs, keeps
values (at most 1 MiB in all) and reports progress. A plugin learns what it was granted at
start (`PLUGIN.grants`); a fetch to a host it was not granted is refused by the app.

A user runs your plugin with **Run…** in Settings or `library.plugins.run`, on the app's shared
Pause, Continue and Cancel. A Pause ends your plugin between two batches and Continue starts it
again at the next one, possibly after a restart: keep in the store whatever must last from one
batch to the next, and never assume one process sees the whole run. A source's evidence also
joins Deep Research for the track, under your plugin's name, and never counts as a kind of
evidence.

## Build it with componentize-py

The component is built from `src/` by the pinned componentize-py 0.25.1, an author-side tool that
is never an app dependency (`scripts/plugin_author_tools.py` pins it by the SHA-256 of every
wheel):

```bash
uv run --frozen python scripts/plugin_author_tools.py requirements > tools.txt
uv venv <tools folder>/venv
uv pip install --python <tools folder>/venv --require-hashes -r tools.txt
uv run --frozen python scripts/plugin_author_tools.py build --tools <tools folder> --source my-plugin/src --module app --output plugin.wasm
```

A Python component is about 18 MB, has one memory and needs about 13 MB of it to start, well
within the 256 MB minimum of Memory per plugin. Two builds of the same source are not the same
bytes, so the reviewed list names the component the project reviewer built from the reviewed source.

## Check it

```bash
uv run beatneat plugin check my-plugin --component plugin.wasm
```

The check reads the layout, the manifest, the README (each network host and each permission
explained), the changelog's entry for the version, the licence and the package rules, says what
the component needs of Memory per plugin (and warns when it needs more than the setting gives),
and runs the component once per contribution on synthetic tracks, in WebAssembly with no
network, reading every answer as strictly as the app does. `--json` prints the report; the exit
status is 0 when it passes and 1 when it is refused. A package can be checked the same way.

## Pack and sign it

```bash
uv run beatneat plugin key create --role author --output author-public-key.json
uv run beatneat plugin pack my-plugin --component plugin.wasm --output my-plugin-1.0.0.mp3cplugin
```

The author key is made once in your computer's keyring (Windows: the Credential Manager); only
its public half is printed or written. `plugin pack` builds the `.mp3cplugin` (the same bytes for
the same files) with the file list `FILES` signed by that key. To try a plugin before it is
reviewed, put its folder in the plugin folder's `development` folder and turn on **Developer
mode** in Settings > Plugins.

## The reviewer signing step

Only the project's designated reviewer signs the reviewed list that lets plugin versions install. The reviewer
key is made in the reviewer's keyring once; it is never replaced and never shown, and only its
public half leaves it. On the desktop this is Settings > Plugins > Installed plugins > Reviewer
signing: **Create reviewer key…**, **Export public key…** and **Sign a reviewed list…**. On the
terminal:

```bash
uv run beatneat plugin key create --output reviewer-public-key.json
uv run beatneat plugin review preview a-1.0.0.mp3cplugin --author-key author-public-key.json --sequence 1 --issued 2026-11-27
uv run beatneat plugin review sign a-1.0.0.mp3cplugin --author-key author-public-key.json --sequence 1 --issued 2026-11-27 --confirm <list SHA-256> --output reviewed
```

`--output` names a new (or empty) folder: the list and its signature are written beside it,
checked together and only then published as that folder, so an earlier list and signature are
never mixed. The desktop makes a new `reviewed-list-<sequence>` folder inside the folder you
choose. The preview shows exactly what the signature covers: each plugin's id and version, the SHA-256
of its package, its component and its file list, its author key and the permissions reviewed,
the list's sequence and date, and the list's own SHA-256. Signing refuses any other list: a
changed package, author key, sequence or date needs a new preview. The exported public key's
`pin` line pins the reviewer key in the release.

## Related documentation

- [Plugins](plugins.md)
- [Plugins that propose](developer-guide.md#plugins-that-propose) in the developer guide
- [Automation: terminal reference](automation.md#terminal-reference)
- [Documentation index](README.md)
