---
name: Feature request
about: Propose a new capability or a change to an existing workflow
title: "[Feature] "
labels: enhancement
---

<!--
Check docs/project-status.md first: the roadmap and known limitations may already cover this.
Large features and schema or safety redesigns need an agreed issue before work starts
(see CONTRIBUTING.md).
-->

## Problem

What are you trying to do, and what gets in the way today?

## Proposed behavior

Describe the change from the user's point of view: what you do, and what BeatNeat does.

## Interfaces affected

Functional changes must stay consistent across every surface (see "Functional interface parity" in
CONTRIBUTING.md). Which ones does this touch?

- [ ] Desktop app
- [ ] Automation capability catalog and CLI (`beatneat automation call ...`)
- [ ] HTTP API
- [ ] MCP server
- [ ] Settings (new or changed option)

## Safety and data considerations

Does this write media, move or rename files, change what Full Auto does unattended, contact a new
online service, or store new data? Describe how Review, backups, Undo, and privacy should behave.

## Alternatives considered

## Additional context

Examples with synthetic data, links to related issues, or references to similar tools.
