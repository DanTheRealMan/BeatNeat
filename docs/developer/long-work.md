# Where BeatNeat reports long work

This is a map of the paths that can keep someone waiting. It groups pages with the same
implementation. A count or time in the table describes what the code can show. Only the
examples under Measurements were timed. A missing callback can still leave a page with
less information.

## Current progress and controls

The strip follows jobs registered in `ui/job_inventory.py`. A running timer proves
the window can refresh. A new count, item or stage has to come from the worker.
The final column distinguishes a check on a component from a timed visit to a page.

| Job | What changes during a wait | Where it can stop | Evidence and limits |
|---|---|---|---|
| Guided setup | Assistant connection and local discovery show elapsed seconds | Leaving ignores the reply | Delayed test with synthetic answers |
| First folder scan and continued scan | File name, count so far and active time. Selected files have a total | Pause saves a batch, Continue stays after the worker exits | Simulated scan events, including a saved position. No large restart trial |
| Library fingerprints, identification, audio checks and processing | Strip shows current stage or count, elapsed time and an estimate when measured | Pause or Cancel at a safe point | Registered jobs checked with a clock, individual services unmeasured |
| Folder coverage, playlists, Library removal, Plex update and removal rescan | Strip follows the worker, including a reported wait | Depends on the operation. A rescan can have to finish | Job display tested, each service still needs a slow run |
| Review lookup, artwork, approvals and Apply | Review step, details and elapsed time. A single write can have no count | Cancel where offered. Backups, verification and writes keep their safety checks | Slow backup during Approve and Apply, separate clock test for the line. Lookup still needs a run |
| Home runs and Full Auto | Local job line or server progress. Old estimates expire | Follows the selected job. A status read can yield to a control request | Synthetic run cards and a blocked status request |
| Duplicates search and removal | Counts as reported, otherwise the strip clock | Cancel search, pause between removal groups | Registered jobs only |
| Activity, large Undo, repair and Full Auto Undo | Preview clock or registered job line, count when reported | Confirmed single changes must settle | Preview tested. Large Undo still needs a run |
| Settings tests, maintenance, backup and restore | Test or job description and elapsed time | Leaving a key test ignores a late reply. Backup and restore must finish | Slow key test and backup simulation. Restore unmeasured |
| Assistant | Time spent waiting for a reply | Stop leaves an unanswered question behind and resets the conversation | Blocked reply with a second question |
| Shared tool checks, plans, changes, actions and Undo | Page and strip use worker counts and current items, or elapsed time | A disposable read may be left behind. A confirmed change keeps its safe point | Slow check, preview, cancelled change and delayed server job |
| Sync to Plex, genres, conversions, leveling, trim, tempo, key and mood | Dedicated view and job line, server estimates when supplied | By phase and operation | Late reply after a cancelled sync tested. Shared job tests do not measure each form |
| Changed files, fingerprint look-alikes, integrity, full decode, covers, MusicBrainz and repair | Current stage or item and job line where registered | By operation | Dedicated dialogs still need timing |
| Cover checks, unreadable files, swaps, mixed covers and reconciliation | Local dialog or job stage, count if supplied | Single changes finish | No independent timing of every dialog |
| Activity, Analytics, Help and other page loads | Local loading text or the linked job | By page | No universal loader or timing guarantee |
| Startup, closing and read-only windows | Recovery step or close wait with time spent. Window access notice explains who can make changes | Wait for protected work, follow the server close policy | Simulated recovery, slow close and a second window |
| Server startup and operation runs | Recovery reports on standard error. Live run reads show stage, elapsed time and reported waits | Controls depend on the run specification | Clock checks across the catalog. Real providers excluded |


The shared adapter list includes Plex artist items, Duplicate albums, Plex playlist repeats,
Artist names, Release IDs, Credits, Copied comments, Missing albums, Give back lost approvals,
Folder artwork, Media servers, Files named as another format and Compare with backup copies.
Give back lost approvals and Media servers have no audit Cancel. Artist names, Plex artist
items and Plex playlist repeats have Cancel. The other eight also allow Pause.
Other entries can open dedicated forms, including Plex playlists, Plex music sidecars,
Write a cover and Research. The live catalog in `ui/tool_catalog.py` and the job inventory in
`ui/job_inventory.py` give the current routing. See the
[control table](../user-guide/the-desktop-app.md#what-each-job-can-do) for safe points.

## What the shared line can prove

`ScopeProgress` separates worker reports from display refreshes. A timer never increments
the count or claims that an unanswered request succeeded. The desktop uses an indeterminate
bar until a total arrives. A quiet step retains its last count and stops predicting a finish
after 15 seconds. A fresh callback clears that warning. Only a reported wait gets a reason.
For a disposable check or preview, Cancel gives the worker a brief chance to return.
If it is still busy after 350 ms, the page ignores its generation and the worker can finish
in the background. A check that uses the writer keeps its existing safe stopping point.
This never detaches a confirmed change or cancels a server job by dropping its status read.

The elapsed timer and last worker event are separate from the estimated time left. Up to
eight recent intervals feed the estimate after three measured intervals. A gap over a minute
starts a new window. The fallback uses the measured active pace and the continuation rules.
A paused or cancelled run keeps its counts as evidence. A progress line grants no permission
to write, retry a change or skip a confirmation.

The operation manager renders the line for live reads. Stored records are snapshots.
Older servers still use the client's count formatter. On the server, Plex artist checks
count tracks as Plex returns pages. Continue can read the catalog again. Server recovery
reports on standard error every three seconds while the server is starting. HTTP readiness
still waits for the existing recovery checks.

## Measurements

- With the offscreen window open, a synthetic Artist names request reported 75,000 of
  300,000, then stopped answering. Cancel made the page available in 375 milliseconds.
  The longest timer gap measured during the wait was 32 milliseconds. The page retained
  the last count and said the rest had not been checked. These were counters in a test
  service. There was no 300,000-song database behind the request.
- `test_live_work.py`, `test_strip_waits.py`, `test_v08xs_job_controls.py` and
  `test_live_run_progress.py` sample
  the shared lines at intervals of at most four seconds. These checks cover catalog keys,
  registered jobs and operation states. They cannot detect an individual page that never
  connects the line or blocks Qt while constructing a view.

- The offscreen Artist names check with a delayed synthetic service remained on its first of
  four parts for over 15 seconds. The original page and strip showed different finish times.
  With the change, both showed 1 of 4, 25 percent and 15 seconds without news. The longest
  gap between timer ticks during the 18-second service simulation was 92 milliseconds.
  This measures the wait on this page only. When the empty result arrived, the page
  said that no file was checked.
- A synthetic check that emitted 300,000 progress callbacks missed the ten-second test
  deadline before the change. The regression test checks that fewer than 300 bar changes
  reach the page and the final count arrives.
- Deterministic clocks exercise a 45-second pause at 56 percent, a queued job, a drive
  wait and a rate limit. These are simulations of specific delays. They do not measure
  a full library scan or the response time of actual providers.
