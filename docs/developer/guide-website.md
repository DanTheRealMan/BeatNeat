# Try the BeatNeat guide offline

The guide includes 32 pages from the [user guide](../user-guide.md),
[upgrade instructions](../beatneat-upgrade.md), [data safety](../data-safety.md),
[glossary](../glossary.md), [providers](../providers.md), [privacy](../privacy.md)
and [AI and terminal examples](../ai-and-cli-examples.md). The
[settings reference](../business-logic.md#settings-reference) adds its index and
the generated pages for each group.

Reading, searching and switching themes work offline. Links to other technical
pages open on GitHub. To add a page, check the inventory in the
[renderer](../../scripts/guide_site/render.py), the [menu](../../scripts/guide_site/theme/main.html)
and the [guide checks](../../tests/unit/test_docs_site.py).

Edit the existing Markdown and regenerate the [generated documents](documentation-style.md#generated-documents)
when their sources change. Build a fresh site after editing. The HTML folder is disposable.

## Build a local copy

The trial uses a separate 64-bit Windows environment with Python 3.12 and the
[pinned wheels](../../scripts/guide_site/requirements-windows.txt). Keep this tool outside
the application environment. With the approved wheels already in the local uv cache, run
the following in PowerShell from the source tree.

```powershell
uv sync --frozen --offline
uv venv --offline --python 3.12 ..\guide-tools
uv pip install --offline --python ..\guide-tools\Scripts\python.exe --require-hashes --only-binary :all: -r scripts\guide_site\requirements-windows.txt
uv run --offline --frozen python scripts\docs_site.py --python ..\guide-tools\Scripts\python.exe --output ..\guide-site
```

Use an output folder that does not yet exist, outside the repository. The script looks for
`beatneat-icon-small.svg` in the app assets. On a branch without the new icon, add
`--brand` followed by the folder containing the approved SVG. Open `index.html` in the
output folder. Move the whole folder together so that pictures, fonts and search keep working.

## Check the result

```powershell
uv run --offline --frozen python scripts\docs_site.py --output ..\guide-site --check
```

The build runs this check automatically. It also lets you check a folder after copying it.

- The project’s locked Markdown reader uses its GitHub-style rules for tables, nested lists
  and alerts. The converter puts those blocks into temporary Markdown pages as HTML so that
  Zensical preserves their structure, including the contents of folded sections.
- An HTML parser checks each finished article against the reading of the source. It compares
  headings, list nesting, table cells, code, link destinations, pictures, folds and text in
  order. Local links and their anchors must resolve. A missing page or a difference fails the
  check. The comparison runs locally, without submitting the guide to GitHub.
- Search reads a local script with one entry per addressable section or setting. The check
  verifies that script against the pages and checks theme files and bundled fonts.
- The local diagrams use the app’s [generated SVGs](../../scripts/docs_diagrams.py) inline or the
  guide’s small flowchart renderer. Both use the same fonts as the rest of the guide.

The comparison allows two changes to the page structure. It keeps the chapter links once
at the end and checks each drawn figure and its labels in place of the Mermaid code block.
The diagram source stays on GitHub. A new diagram syntax needs a local renderer before the
build can pass.

For a manual check, open Review and apply, switch between Daylight and Midnight, and check
the picture. Search for `backup_strategy` and select the setting. Its explanation opens
even if the section was folded. In the browser’s network panel, page loads and searches
should use local files only.
