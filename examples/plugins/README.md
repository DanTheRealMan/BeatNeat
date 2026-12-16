# Example plugins

Three example plugins of BeatNeat's plugin API 1.0, one of each kind, each laid out as a
template to copy:

| Plugin | Kind | What it does |
|---|---|---|
| [Library Catalogue Source](library-catalogue-source/README.md) | source | Release years from the German National Library's catalogue |
| [Capital Letters Check](capital-letters-check/README.md) | check | Readable titles and album names for text in capitals or small letters |
| [Credits Index](credits-index/README.md) | report | Composers, producers and labels, with their tracks, albums, artists and years |

Each one has a `README.md` (what it does, what it sends where, each permission and why),
`plugin.toml`, `src/` (its Python, with the SDK in `src/beatneat_plugin`), `tests/` (tables of cases
on synthetic data), `CHANGELOG.md` and `LICENSE.txt` (MIT).

They ship **unsigned**: a plugin installs only when the project's reviewed list names it, and only
the designated reviewer signs that list (`beatneat plugin review preview`, then `plugin review sign`). To
try one, build its component and install it in developer mode; see
[Writing a plugin](../../docs/plugin-authoring.md).

`sdk/beatneat_plugin` is the SDK every example copies unchanged; a test checks the copies.
