# Bundled fonts

BeatNeat ships three open-licensed font families so its text looks the same on every computer.
At start, before the first window opens, `src/beatneat/ui/fonts.py` registers every `.ttf` and
`.otf` file in this folder with Qt (`QFontDatabase.addApplicationFont`). A file that is missing or
cannot be read is skipped: each style sheet names the next family of its stack, so the interface
falls back to the Windows face below, and the diagnostic log records the fallback once.

| File | Family | Used for | Fallback |
|---|---|---|---|
| `Barlow-SemiBold.ttf` | Barlow SemiBold (600) | Titles and headings | Bahnschrift, Segoe UI |
| `IBMPlexSans[wdth,wght].ttf` | IBM Plex Sans, variable (Regular 400 and SemiBold 600 are used) | Body text, labels, captions, buttons | Segoe UI |
| `IBMPlexMono-Regular.ttf` | IBM Plex Mono Regular (400) | Paths, file names, fingerprints, setting keys | Cascadia Mono, Consolas |
| `IBMPlexMono-SemiBold.ttf` | IBM Plex Mono SemiBold (600) | Key names in key hints | Cascadia Mono, Consolas |

## Licence

All three families are licensed under the SIL Open Font License, Version 1.1. Each family's
licence text is kept beside its files:

| Licence file | Family | Copyright |
|---|---|---|
| `Barlow-OFL.txt` | Barlow | Copyright 2017 The Barlow Project Authors (https://github.com/jpt/barlow) |
| `IBMPlexSans-OFL.txt` | IBM Plex Sans | Copyright © 2017 IBM Corp. with Reserved Font Name "Plex" |
| `IBMPlexMono-OFL.txt` | IBM Plex Mono | Copyright © 2017 IBM Corp. with Reserved Font Name "Plex" |

The OFL lets the fonts be bundled, embedded and redistributed with software, also commercially,
as long as the licence travels with them, the font files are not sold on their own, and a modified
version is not distributed under a Reserved Font Name. IBM Plex has the Reserved Font Name "Plex";
BeatNeat ships the IBM Plex files unmodified, so they keep their name. See also
`THIRD_PARTY_NOTICES.md` at the repository root.

## Shipped files

Since 0.8.4 the release ships these seven files. The four font files are byte for byte as their
projects publish them (Git detects them as binary, so the repository's one `.gitattributes` rule,
`* text=auto eol=lf`, never converts them). The three licence texts keep their words unchanged and
are stored like every repository text file: LF line endings (IBM Plex publishes them with CRLF)
and no trailing spaces.

| File | Size (bytes) |
|---|---|
| `Barlow-SemiBold.ttf` | 108,348 |
| `IBMPlexSans[wdth,wght].ttf` (variable: width and weight axes; its named SemiBold instance gives the 600 weight) | 537,244 |
| `IBMPlexMono-Regular.ttf` | 135,580 |
| `IBMPlexMono-SemiBold.ttf` | 140,216 |
| `Barlow-OFL.txt` | 4,376 |
| `IBMPlexSans-OFL.txt` | 4,362 |
| `IBMPlexMono-OFL.txt` | 4,362 |

Registered, they give Qt the families `Barlow` (SemiBold), `IBM Plex Sans` (Thin to Bold, from the
variable font) and `IBM Plex Mono` (Regular and SemiBold).

## Adding or updating the files

The files come from the families' official releases (Barlow: Google Fonts or
github.com/jpt/barlow; IBM Plex: github.com/IBM/plex). Use the exact file names above, add the
family's `OFL.txt` under the licence file name above, and keep this folder free of other files
than fonts, licences and this README. `tests/unit/test_bundled_fonts.py` checks the loader.
