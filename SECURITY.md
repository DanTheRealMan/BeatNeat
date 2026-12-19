# Security policy

BeatNeat changes user media only through reviewed, transactional workflows and talks to online
providers only when you enable them. This page explains which versions receive security fixes, how
to report a vulnerability privately, and how the application handles secrets. Reports that help
keep those boundaries intact are welcome.

## Supported versions

Only the latest development version on the default branch (`master`) receives security fixes.
Older commits, tags and releases are not patched; update to the latest default-branch version
before you report, and say which commit you tested.

| Version | Supported |
|---|---|
| The latest development version on the default branch | Yes |
| Any older commit, tag or release | No |

## Reporting a vulnerability

> [!IMPORTANT]
> Report vulnerabilities privately. Do not open a public issue, discussion or pull request that
> describes an exploit.

1. **Preferred:** open a private advisory with GitHub's **Report a vulnerability** button on the
   repository's **Security** tab
   (<https://github.com/DanTheRealMan/beatneat/security/advisories/new>).
2. If private vulnerability reporting is unavailable, contact the maintainer
   ([@DanTheRealMan](https://github.com/DanTheRealMan)) privately through GitHub and ask for a
   private channel before you share details.

Please include:

- the affected version or commit;
- the safety boundary involved (for example file transactions, backups and Undo, Review authority,
  the network policy, credentials, or the automation API and MCP interfaces);
- a minimal reproduction that uses synthetic media fixtures and temporary directories;
- the impact you observed and any containment you suggest.

> [!WARNING]
> Never include real music files, personal library paths, database contents, provider payloads,
> logs with personal data or credentials. Do not test destructive cases against a real library.

The maintainer acknowledges the report, agrees a fix and a disclosure date with you, and credits
you in the advisory unless you prefer otherwise. Fixes are published as follow-up commits on the
default branch and noted in [`CHANGELOG.md`](CHANGELOG.md).

## Secrets handling

- **Credentials** for providers and integrations (AcoustID, Discogs, fanart.tv, TheAudioDB,
  Last.fm, Brave Search, the Plex token and the optional GitHub token for update checks) are stored
  in the operating-system keyring, which is Windows Credential Manager on Windows. Settings keep
  only opaque `keyring:beatneat/<provider>` references, and portable settings profiles exclude
  them. Entries of 0.9.0 and earlier, under `mp3-cleaner`, are copied and stay until the key is
  removed in BeatNeat.
- **Resolution.** Secret values are resolved only for an explicit online operation. They are never
  written to the database, provider caches, exports, History, crash reports or logs; structured log
  events are redacted before rendering, and provider cache payloads reject credential-like keys.
- **The automation HTTP API** listens on loopback by default and requires a bearer token: `--token`,
  else the `BEATNEAT_API_TOKEN` environment variable, else a stable token BeatNeat generates
  once and keeps in the OS credential store.
- **A local `.env` file** is for development only, is ignored by Git, and must never be committed,
  printed or attached to a report.

See [`docs/privacy.md`](docs/privacy.md) and [`docs/data-safety.md`](docs/data-safety.md) for the
full data and write-safety model, and
[`CONTRIBUTING.md`](CONTRIBUTING.md#security-and-data-safety) for the boundaries every change must
preserve.
