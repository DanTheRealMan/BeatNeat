# UI design target

The [design specification](design-spec.md) describes BeatNeat's implemented interface contract.
It covers the workspaces, controls, colours, type, state vocabulary and write dialogs. Check
`src/beatneat/ui/` and the test suite for exact behaviour. The [desktop guide](../user-guide/the-desktop-app.md)
shows the application in use.

## For contributors

Read `design-spec.md` before you change a screen, then check the running application in both
themes and at the largest Text size.

- Colours come only from `THEME_TOKENS` in `src/beatneat/ui/theme.py`; no widget names a raw
  colour. Both themes are generated from that one dict.
- Research provides an operational bounded original-album lookup with structured provenance.
  Bounded Bulk Apply/Undo is operational and uses the same file protections as individual writes.

## For AI agents

Read `design-spec.md` in full before you propose UI changes. It states which colours may be used for
what, and which behaviours are non-negotiable: colour-independent state, 24 × 24 px pointer
targets, contrast in both themes, SQL-side sorting and no permanent-delete fallback in Duplicates.
Research changes must keep bounded queries, structured provenance and an honest unresolved
outcome.

> [!WARNING]
> Three constraints are easy to violate by accident:
>
> - **Amber is reserved for controls and summaries that change files** (the `write*` tokens). Do
>   not use it for warnings, states, charts or general emphasis: a screen with no amber cannot
>   change anything on disk.
> - **No internal rule codes.** Name a rule by its setting label. The API and the MCP tools name
>   it the same way: by its name and its setting key.
> - **Research is bounded evidence gathering, not arbitrary browsing.** Keep its
>   structured-provider, rate, cache and no-media-write boundaries.

## Scope

The specification covers every workspace, the shell, the write and Undo dialogs, messages and the
two former P2 surfaces (Bulk Apply and Research). It does not cover the CLI or packaging.

## Related documentation

- [Documentation index](../README.md)
- [User guide: the desktop app](../user-guide/the-desktop-app.md)
- [Architecture](../architecture.md)
