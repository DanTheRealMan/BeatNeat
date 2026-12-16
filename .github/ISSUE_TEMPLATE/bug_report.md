---
name: Bug report
about: Report incorrect behavior, a crash, or a failed write with a synthetic reproduction
title: "[Bug] "
labels: bug
---

<!--
Security problems: do not file them here. Report them privately as described in SECURITY.md.
Never attach real music files, personal library paths, database files, logs with personal data,
provider responses, or credentials. Replace paths with synthetic ones such as
D:\Music\Artist\Track.mp3.
-->

## Summary

What went wrong, in one or two sentences.

## Version and environment

- BeatNeat version (Help > More > About BeatNeat or `beatneat --version`):
- Installation method (Windows setup, guided installer, source, wheel or Docker):
- Operating system and version:
- Python version (source installs):
- Interface: desktop app / automation CLI / HTTP API / MCP
- Library location: local disk / mapped drive / UNC network share

## Report for help

If available, please attach the report for help. Open the icon beside the clock and
choose **Health and logs > Logs > Make a report…**. Read the preview, then choose
**Save the report…** and attach the text file only if you are comfortable sharing it.
If you cannot open BeatNeat, describe what happened instead. Never attach raw logs,
music, credentials, backups or databases.

## Steps to reproduce

1.
2.
3.

Use synthetic MP3 fixtures (for example from `beatneat seed-uat --root <new empty folder>`)
where possible.

## Expected behavior

## Actual behavior

Include the exact error text, the operation name (for example `library.full_auto.execute`), and
the relevant History or Activity entry. Redact paths and names that identify your library.

## Data safety

- [ ] No media file was changed unexpectedly.
- [ ] A file was changed, moved, or lost. Describe it, and say whether History offers Undo.

## Additional context

Settings that matter (naming template, path update mode, backup strategy), screenshots made with
synthetic data, and anything else that helps.
