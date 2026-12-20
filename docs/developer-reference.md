# Developer reference

The technical detail behind the [developer guide](developer-guide.md), grouped by subsystem: the
modules, functions, constants, journals, setting keys and operations of each mechanism, and the
invariants a change must keep. It is written for contributors who are about to change one of these
mechanisms. Open a subsection for its notes, or search the page for a function, setting or operation
name.

Back to the [developer guide](developer-guide.md) or the [documentation index](README.md).

> [!NOTE]
> Names in this reference are checked against the code when the reference is written, but the code
> is the source of truth. Update the matching subsection in the same change as the code.

## Contents

- [Scanning, inventory and paths](developer-reference/scanning-inventory-and-paths.md) (11 subsections)
- [Audio formats, conversions and repairs](developer-reference/audio-formats-conversions-and-repairs.md) (19 subsections)
- [Identification and the MusicBrainz mirror](developer-reference/identification.md) (25
  subsections)
- [Deep Research and the release engine](developer-reference/deep-research.md) (49 subsections)
- [Review, reviewer decisions and History](developer-reference/review-and-history.md) (12 subsections)
- [Full Auto, tranches, batches and operation runs](developer-reference/full-auto-and-runs.md)
  (55 subsections)
- [The write path](developer-reference/the-write-path.md) (44 subsections)
- [Artwork](developer-reference/artwork.md) (40 subsections)
- [Genres: junk genres, the genre rules and the genre
  repair](developer-reference/genres.md)
- [Remembered reads and their invalidation](developer-reference/remembered-reads.md) (2
  subsections)
- [Duplicates](developer-reference/duplicates.md) (26 subsections)
- [Plex](developer-reference/plex.md) (46 subsections)
- [Media server integrations](developer-reference/media-servers.md)
- [Library audits](developer-reference/library-audits.md) (13 subsections)
- [Settings, curation rules and profiles](developer-reference/settings-and-rules.md) (15 subsections)
- [Automation service and transports](developer-reference/automation-service.md) (22 subsections)
- [Desktop UI](developer-reference/desktop-ui.md) (38 subsections)
- [Database, migrations and retention](developer-reference/database.md) (27 subsections); every
  table and column is in the [data model and data dictionary](data-model.md)
- [Providers and network](developer-reference/providers-and-network.md) (14 subsections)
- [Tests and CI](developer-reference/tests-and-ci.md) (24 subsections)

## See also

- [Developer guide](developer-guide.md): the starting point, with the repository map.
- [Architecture](architecture.md): the layers and boundaries these subsystems sit in.
- [Data model and data dictionary](data-model.md): every table, column and relationship, and the
  features that write and read them.
- [Main window map](developer/main-window-map.md): where each part of the desktop window lives.
