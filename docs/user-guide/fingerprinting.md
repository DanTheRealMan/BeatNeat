# Fingerprinting

**[User guide](../user-guide.md)** · Previous: [Scanning and the library](scanning-and-the-library.md) · Next: [Providers and accounts](providers-and-accounts.md)

You can identify a recording by its sound even when the title or artist is missing.
A tool on your computer makes a short description of the sound, called an acoustic
fingerprint.

The tool is Chromaprint's `fpcalc`. For an online match, the app sends the fingerprint
and the track's duration to AcoustID. The audio stays on your computer. The lookup uses
both the application's AcoustID API key and your own AcoustID user API key.
[Connect your AcoustID account](providers-and-accounts.md#acoustid) to get a personal key.

## Install fpcalc

On supported Windows PCs, choose **Get Chromaprint** in setup or under **Settings >
Identification and research > Fingerprints**. Review the source, version, download size
and licence. If you agree, BeatNeat checks the archive size and SHA-256, extracts the tool
and tests it. **Finish** in setup or **Save** in Settings records the path.

The tool lives under `programs` in BeatNeat's data folder. No administrator access is needed.
Updates and the Windows uninstaller keep it. The guided uninstaller asks about the program data.
To use an existing copy, select **Choose fpcalc…**. The **Website** button opens the
[Chromaprint download page](https://acoustid.org/chromaprint).

Another Windows option is the official AcoustID package with Winget.

```powershell
winget install --exact --id AcoustID.Chromaprint
fpcalc -version
```

The Winget package provides a stable alias under `%LOCALAPPDATA%\Microsoft\WinGet\Links`. BeatNeat accepts either `fpcalc` or the absolute path of `fpcalc.exe`; set it in
**Settings > Identification and research > Fingerprints** (`fingerprint_executable`) if it is not on `PATH`.

BeatNeat recommends Chromaprint 1.6.2 or later. Version 1.6.1 fixed a heap overflow and 1.6.2
includes that fix. [Chromaprint 1.6.1](https://github.com/acoustid/chromaprint/releases/tag/v1.6.1) ·
[Chromaprint 1.6.2](https://github.com/acoustid/chromaprint/releases/tag/v1.6.2)

`beatneat automation status` shows the version and gives upgrade advice for older copies.
The HTTP and MCP status results include the same details. BeatNeat checks the selected
executable once per session and keeps fingerprinting if it finds an older version. With WinGet,
use `winget upgrade AcoustID.Chromaprint`. On macOS with Homebrew, use
`brew upgrade chromaprint`. The Linux commands correspond to the package manager you use.
[Chromaprint downloads](https://acoustid.org/chromaprint)

BeatNeat runs `fpcalc` as an argument-list subprocess, validates its JSON output, enforces a
timeout, and hides the child console window on Windows.

On Windows, BeatNeat starts `fpcalc`, `ffmpeg` and `ffprobe` from the file a Winget alias (or any
other symbolic link or junction) points to, not through the alias itself. Windows keeps a little
kernel memory for every program started through a link and only frees it when the PC restarts, so
starting these tools once or more per track through the alias held gigabytes after a few weeks. The
setting still names the program the same way (`fpcalc` or a path), and a path on a mapped drive is
never turned into its network-share path.

## When fpcalc is missing or cannot read a file

If the executable is missing, the state after an attempt is:

> **Blocked — fpcalc is unavailable or unconfigured on this machine**

This is not success, and identification does not start. Records that were never attempted
correctly stay **Not started**.

When `fpcalc` cannot decode a file (typically *Error reading from the audio source (Invalid data
found when processing input)*, caused by a stray block inside an old MP3's audio stream), BeatNeat fingerprints a temporary copy that holds only the complete audio frames and deletes it
afterwards; the file itself is not changed. If even that fails, the fingerprint stays **Failed**
with the `fpcalc` reason, but Deep Research still identifies the track from its tags, file name
and duration and says so in its result. Missing, empty or unreadable files stay blocked. See
[How BeatNeat works](../business-logic/safety-gates.md#undecodable-audio-fingerprinting).

## Fingerprint the whole library

`library.fingerprint.missing` fingerprints every Library file that was never fingerprinted, in
chunks. Submit it as an operation run: it shows its progress, stops between files when cancelled
or paused, and a resume continues with the files still missing.

| Setting (**Settings > Identification and research > Fingerprints**) | Default | Effect |
|---|---|---|
| **Missing fingerprints: skip folders** | none | Folders to leave out, for example `Audio Books; Podcasts`: a folder name anywhere in a path, or a folder path. |
| **files per chunk** | 256 | Files each chunk holds. |
| **fpcalc processes** | 3 | `fpcalc` processes that run at once. |

Writes keep running beside it: each chunk holds only its own files, and a chunk whose file is
being written waits for that write. Stored fingerprints make the duplicates audit's
matching-fingerprint proofs cheap.

## Pause, Continue and Cancel

Fingerprinting from Library has **Pause**, **Continue** and **Cancel…** in the Library's header
and the activity strip. Pause ends after the current file; the fingerprints stored so far stay.

**A paused job survives a restart.** The files a Pause left are kept on disk beside the
library's database. Closing BeatNeat while fingerprinting runs pauses it the same way.

- At the next start the job shows paused, for example "2 of 5 files done".
- **Continue** fingerprints exactly the files left, in order, and the time left carries on.
- **Fingerprint** asks first: **Continue from 2 of 5 files** or **Start over**.
- A paused automatic batch continues that batch, then the automatic batches go on.
- **Cancel…** forgets the files left.

## Automatic fingerprinting after a scan

**Settings > Identification and research > Fingerprints > Automatic fingerprinting** (`automatic_fingerprinting`, off by
default) queues newly inspected files after a scan in cancellable 500-file batches. The explicit
**Fingerprint** action stays available for selected files either way.

## Short clips, decode failures and windowed comparison

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Clips under 30 s** | `fingerprint_short_clip_containment` | Containment | A clip shorter than 30 s is the same recording when it lies inside a longer copy over at least 80 % of its length; or short clips are not compared. |
| **Clips under 3 s** | `fingerprint_too_short` | Too short to fingerprint | A clip Chromaprint cannot fingerprint is recorded as "too short to fingerprint" and its writes are not gated; or it counts as a failed fingerprint. |
| **Fingerprint decode fallback** | `fingerprint_decode_fallback` | Decode and fingerprint again | A file `fpcalc` cannot read to its end is fingerprinted from ffmpeg's error-tolerant decode; or `fpcalc`'s own result stands. |
| **Fingerprint failures from an older version** | `fingerprint_retry_outdated_failures` | Retry automatically | A file whose fingerprint failed under an older version of the fingerprint tools is fingerprinted again once (see below); or only when asked; or never. |
| **Windowed fingerprint comparison** | `fingerprint_window_compare` | On | Undecided fingerprint pairs are compared in 15-second windows (another mix of the same take, another recording or an edit); or the whole-file comparison alone decides. |

## Fingerprint failures from an older version

Each fingerprint attempt records the version of BeatNeat's fingerprint tools; a failure recorded
without one (by an older BeatNeat) counts as older. Most such failures fingerprint at once with
today's tools (210 of 241 on one library). Under **Fingerprint failures from an older version** =
*Retry automatically* (the default), Fingerprint missing files includes them, Identify, Deep
Research and Process fingerprint such a file again before they give up on it, and Home's Library
quality offers **Preview retry…**.

*Only when asked* leaves them to the retry preview (or `library.fingerprint.missing` with `retry_outdated`);
*Never* leaves them failed. A failure on the current version is never retried by this setting, so
nothing loops; each failure records why the audio can't be read (see [Unreadable
files](scanning-and-the-library.md#unreadable-files)).

## When the fingerprint names another act

- **Settings > Identification and research > Recording identity > Fingerprint names another act** (`identity_fingerprint_conflict`, default
  *Hold it for a listen*): a file whose AcoustID match names another act's recording, or a likely
  sound-alike, or a file `fpcalc` cannot read, waits for a listen. The alternatives let research
  lead with the fingerprint's identity, or follow the tags.
- **Fingerprint alignment window** (`fingerprint_alignment_max_seconds`, 60 s, 10-90 s): how many
  seconds either way two copies' fingerprints are aligned for the twin and hold checks (a coarse
  pass, then a fine alignment around the best offset).

**See also:** [Providers](../providers.md) · [What is sent to providers](../data-safety.md#what-is-sent-to-providers) · [Fingerprints and AcoustID](../business-logic.md#fingerprints-and-acoustid)

**[User guide](../user-guide.md)** · Previous: [Scanning and the library](scanning-and-the-library.md) · Next: [Providers and accounts](providers-and-accounts.md)
