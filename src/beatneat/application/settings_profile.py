"""Credential-free, machine-portable user-settings profiles."""

from __future__ import annotations

import json
import os
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from beatneat import __version__
from beatneat.config import (
    AUDD_DESKTOP_CONSENT_FIELDS,
    RETIRED_STALE_HOLDS_FIELD,
    RetiredSettingValue,
    UserSettings,
    retired_setting_values,
)
from beatneat.domain.naming import NamingError, validate_naming_template
from beatneat.domain.path_limits import bounded_operation_name

# The profile schema history: each release that added portable settings raised the schema,
# and the V0xxx_PROFILE_FIELDS sets below name the settings each one added, so an older
# profile is read with exactly the fields it holds.
# 0.8.64 (v107, V0864_PROFILE_FIELDS, one set per topic): whether the Library is measured for mood,
# tempo and key in a nightly window, the window's start and end, and what it measures
# (V0864_OVERNIGHT_MEASURE_PROFILE_FIELDS), and when the playlist index checks the whole library
# (V0864_PLAYLIST_CHECK_PROFILE_FIELDS: in the background, at each Apply, once after start-up or
# only after scans and on request), and what JRiver gets when Duplicates removes a copy
# (V0864_JRIVER_PROFILE_FIELDS: the history to carry, your own JRiver fields, and whether the
# removed copy's old entry goes), and how often Plex's whole play history is read again on its own
# (V0864_PLEX_PLAYS_PROFILE_FIELDS). Whose Plex plays count stays this computer's
# (V0864_PLEX_PLAYS_MACHINE_LOCAL_FIELDS). A v106 profile (0.8.63) imports without the 0.8.64 fields
# and the receiving computer keeps its own values for them.
# 0.8.63 (v106, V0863_PROFILE_FIELDS, one set per topic): JRiver Media Center's and Kodi's
# behaviour choices (V0863_MEDIA_SERVERS_PROFILE_FIELDS: when their follow-ups are sent, what a
# moved file's entry does, the daily copy of ratings and plays, the request pace, Kodi's scan of
# the folders moved files left, its carried history, rating field, Clean and cover refresh) and
# how the Genre explorer counts (V0863_GENRES_PROFILE_FIELDS: its year, tracks with several
# genres, genres outside the families, artist names and plays from several programs), and
# whether Apply converts an approved MPEG Layer II file under an .mp3 name first
# (V0863_LAYER_II_APPLY_PROFILE_FIELDS). The
# JRiver connection, the Kodi devices and the trusted certificates stay this computer's
# (V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS). A v105 profile (0.8.62) imports without the 0.8.63
# fields and the receiving computer keeps its own values for them.
# 0.8.62 (v105, V0862_PROFILE_FIELDS, one set per topic): what closing the window does to a
# server job it started or continued (V0862_JOB_CONTROLS_PROFILE_FIELDS), and the plugins'
# proposal limits per run and per day, what removing a plugin does with its waiting proposals and
# whether plugin evidence joins Deep Research (V0862_PLUGINS_PROFILE_FIELDS). Review in a browser
# and Apply from browser Review add no portable setting (V0862_BROWSER_REVIEW_PROFILE_FIELDS is
# empty). Their twelve settings, and whether plugins may run, their folder, developer mode,
# automation installs and each batch's time, memory and processor share, are this computer's
# (V0862_MACHINE_LOCAL_FIELDS): a profile can neither turn the browser or plugins on nor grant
# them anything, and importing one keeps this computer's values. A v104 profile (0.8.61) imports
# without the 0.8.62 fields and the receiving computer keeps its own values for them.
# 0.8.61 (v104, V0861_PROFILE_FIELDS, one set per topic): the Missing albums report's release
# types, official releases only and title match, what the lossless gain method does to AAC
# files, whether a WAV tag write also writes the RIFF INFO list and in which text, whether Full
# Auto and processing convert WAV files or tag them in place, how old a MusicBrainz match must
# be before it is checked again, what Back and Forward step through, what a click on an
# Analytics chart does, whether files with a video track take part in Duplicates, what Apply
# does with a damaged approved file, how long a check before an Apply may go without progress,
# and whether a move or rename finds playlists with the playlist index and how often it lists
# every folder again; a v103 profile imports without them and the receiving computer keeps its
# own values. v104 adds no machine-local field and no display
# preference.
# 0.8.60 (v103, V0860_PROFILE_FIELDS, one set per topic): Library's recent-changes window and
# outside changes, whether local playlist files follow confirmed file changes, the Plex
# playlist repeat settings, the Wikidata release evidence and the show posters; a v102 profile
# imports without them and the receiving computer keeps its own values. Its display
# preferences (the Library details pane and cover thumbnails) and its machine-local settings
# (setup's saved downloads, the AudD pilot's consent and Last.fm tags) stay on this computer.
# 0.8.59 (v102, V0859_PROFILE_FIELDS, one set per topic): Library container folders, the
# re-audit's backup copies, Review's album agreement and the accuracy report's and refit's
# minimum samples, the tag editor's custom fields and whether tags from names may replace filled
# tags; a v101 profile imports without them and the receiving computer keeps its own values. Its
# display preferences (the interrupted-runs window and the approval pace) stay on this computer
# (V0859_LOCAL_DISPLAY_FIELDS).
# Tag editor and CSV import preferences start in v98. 0.8.58 (v101, no new field): the tag
# editor's track limit (tag_editor_batch_size) also accepts null (Unlimited) and numbers up to
# 1,000,000; every value an older profile holds (1 to 256) is still valid.
# Home and Tools (v97) add portable layout, check-up and warning preferences.
# 0.8.47 (genre hierarchy): v92 adds genre order and Discogs style offers
# (V0847GT_PROFILE_FIELDS).
# 0.8.x (unreleased; Review hover card and recovery cleanup): v79: what hovering a Review row
# shows (review_row_hover; V08XH_PROFILE_FIELDS).
# 0.8.x (unreleased; Smaller database): v80: how the database stores its large documents
# (database_compression; V08XZ_PROFILE_FIELDS).
# 0.8.37 (part AI; v82): the AI research report and cover image reading (providers, Claude
# models, what a report sends, searches, budgets, and whether answers join research;
# V0837AI_PROFILE_FIELDS); their Ollama models and address are machine-local
# (V0837AI_MACHINE_LOCAL_FIELDS).
# 0.8.37 (part LA; v82): how research's typographic marks in titles and albums are written
# (research_punctuation), whether a write moves files out of hidden folders (hidden_folders) and
# whether Plex scans the folders moved files left (plex_rescan_former_folders;
# V0837LA_PROFILE_FIELDS).
# 0.8.37 (part RP; v82): the field write policies (field_policy_*) and how the Full decode
# check judges and holds what it finds (decode_verify_sensitivity, decode_verify_damaged_files;
# V0837RP_PROFILE_FIELDS). Its two machine-local rows (decode_verify_workers,
# decode_verify_share_pause_ms) are this computer's.
# 0.8.36 (parts AC, LM and DQ; one v81): which proposals gather hard-track evidence and its
# sources (part AC, accuracy on hard tracks; V08XAC_PROFILE_FIELDS), how a file stores several
# genres (part LM, known limitations; genre_multi_value_format; V0836LM_PROFILE_FIELDS), and how a
# repairable finding ranks against a clearly better copy, the proof a duplicate needs and how the
# re-audit's swaps are approved (part DQ, duplicate ranking; V0836DQ_PROFILE_FIELDS).
# 0.8.37 (part QX; v82): genres an older write lost, the scheduled Library manifest check and
# the comparison with backup copies (V0837QX_PROFILE_FIELDS).
# 0.8.37 (part LE; v82): when Review reads its whole queue again after changes
# (review_queue_reread_seconds; V0837LE_PROFILE_FIELDS).
# 0.8.x (unreleased; fingerprint failures, unreadable files and personal names): v78: when a
# name's personal words mark a file as a personal recording (content_personal_name_words),
# whether failures of an older fingerprint engine are retried (fingerprint_retry_outdated_failures)
# and whether albums Plex split after a batched write are merged
# (plex_merge_split_albums_after_writes; V08XY_PROFILE_FIELDS).
# 0.8.x (unreleased): v77, one schema for two sets of settings. Values that match their
# approval: whether Full Auto sends a kept album's proposal back to Review after an identity-only
# write (kept_release_follow_up) and whether files whose content is another format than their
# extension are renamed (content_mismatch_files; V08XC_PROFILE_FIELDS). Lossless audio repairs:
# what Full Auto does with an MP3 whose only finding is a wrong duration header
# (duration_header_handling; V08XD_PROFILE_FIELDS).
# 0.8.25 (Plex ratings and plays follow renamed files): v76: whether a renamed file's Plex
# user data follows it (plex_rename_user_data_carry; V08XRC_PROFILE_FIELDS).
# 0.8.x (unreleased): v75, one schema for two sets of settings. Paths too long to write: whether
# a write renames a file whose path is too long to keep (over_long_paths: shorten or skip;
# V08XT_PROFILE_FIELDS). Identification fixes: a fingerprint-confirmed edit's parent album
# (album_choice_fingerprint_edit), the MusicBrainz mirror's busy retries
# (musicbrainz_mirror_busy_retries) and the browse time limit
# (musicbrainz_browse_time_limit_seconds) (V08XF_PROFILE_FIELDS).
# 0.8.21 (genres): v74: junk genres, one spelling per genre, single or multiple
# genres, descriptors, content labels, merges and the genre repair's sources and scope
# (V08XP2_PROFILE_FIELDS); its mirror folders are machine-local.
# 0.8.19 (cover ties): v73: whether a Mixed covers album whose pictures tie is offered for
# the user's pick (mixed_covers_ties).
# 0.8.17 (mixed covers and banners): v72: the album's main cover that Use the album's main
# cover writes (mixed_covers_main_cover) and whether compilation albums are left out of Mixed
# covers (mixed_covers_compilations). The cache-space banner's thresholds are machine-local.
# 0.8.15 (speed and cover freshness): v71: whether a write's stale cover facts are read
# again after it (cover_facts_at_write).
# 0.8.14 (the Albums view and the cover facts): v70: the Albums view's Small
# cover threshold (albums_small_cover_min_pixels) and how it tells a live show
# (albums_live_show_detection); the Read cover facts job's parallel reads
# (cover_facts_read_workers) and whether a scan records cover facts (cover_facts_at_scan).
# 0.8.11: v69: the starting profile settings start from
# (settings_starting_profile) and the desktop's Always show advanced switch
# (settings_show_advanced).
# 0.8.7 (the Assistant side panel): v68: the Assistant's on/off switch, its provider, its Claude
# model and its privacy level (its endpoint and its OpenAI-compatible or Ollama model are
# machine-local; its keys live only in the Windows Credential Manager).
# 0.8.5: v67: Review's evidence drawer, closed until asked for or always shown
# (review_evidence_drawer).
# 0.8.4: v66: the desktop's Row height (table_row_height_mode), its Windows notifications for
# long jobs that finish while the window is in the background (windows_notifications) and
# the library statistics snapshots' retention (library_statistics_retention).
# 0.8.1: v65: unfetchable Plex posters in plex.check, the poster upload's re-encoded copy, the
# poster audit's workers, the poster repair's cover choice and the misidentified-album check;
# the regroup's shared containers; the database-backup fallback through Plex's log download;
# the RIFF-wrapped MP3 repair offer; joint credits' non-act tails and the single-artist check.
# 0.8.0: v64: one artist's credited name in plex.check; the duplicates audit's album scope;
# standing refusals checked with every member; transient standing refusals expired; the
# removal receipts' user-data carry; the stale-report headline; the same-name split offer.
# 0.7.99: v63: same-name acts in one Plex artist and their catalog titles; dateless album
# writes' compilation frames; the MusicBrainz mirror's fallback, wait, health check and alert;
# joint credits whose MusicBrainz ids name one member and where their members' ids come from;
# the user-data audit's and restore's backup cache, plan reuse, live Plex lookup and parallel
# reads.
# 0.7.98: v62, one schema for two sets of settings. A removed duplicate's user data (whether a
# removal carries the removed copy's Plex rating, plays and tags and its file rating frames,
# which retained copy receives them and how ratings, play counts, Plex tags and file frames
# merge). A reviewer's agent-match override, the candidates' identity check and the files'
# contradicting MusicBrainz artist ids; unsupported and zero-length audio, damaged sources'
# containers, the Library manifest; the duplicates pass during a Plex outage, numbered titles,
# replacement copies outside the Library; Plex health: long outages and failed database
# backups (the Plex database folder is machine-local).
# 0.7.97: v61, one schema for two sets of settings. The write path and accuracy (reviewers'
# values written as given, album-artist convergence within one act and in the
# preferred-spelling order, frames-only write backups, numbered repeated titles (rule (dh)),
# the tranche's source checks and damaged-source report, display-only spellings, taken file
# names, approvals seconds apart, film premiere dates, the fingerprint decode fallback, the
# windowed fingerprint comparison and the stereo re-recording signal). Plex, operations and
# add-ons (the regroup verification's settle, mixed duplicate-album groups, MPEG Layer II under
# an .mp3 name (rule (dj)) and its conversion bitrate, Plex agent matches of same-named acts;
# the speech add-on's device, compute type, threads and download policy are machine-local).
# 0.7.96: v60, one schema for three sets of settings. Rules (cv)-(dg) (the length and
# fingerprint over tags, long versions on the LP, remix-titled closest versions, album rips
# left intact, longer tape rips, independent debuts, reissue-added soundtrack songs, outtakes
# on remasters and remasters' quality, regional twins, the printed original edition's title,
# implausible MusicBrainz dates, a single in a composer soundtrack's month) and the
# contradictions audit's release facts and aligned identity. Rules (cn)-(cu) (non-music
# content and its groupings), clearing fields in values rows, short clips' fingerprints,
# representative-cover keywords and same-name acts, Plex regrouping after tag writes and the
# post-scan sweep; the speech-recognition choice and its model are machine-local. The Plex
# tail of a batch (where a tranche's delayed Plex re-checks run, their delay, the Artist wait,
# Plex differences kept after a repair, one poster upload per album), reviewed covers from the
# store, the hold memory, artwork discovery during a cooldown, research beside writes and the
# Deep Research lanes.
# 0.7.95: v59 (rules (cg) and (ch): the act's own billing name and the recording's own first
# release over an edition another rule names; rules (cj)-(cm); the rule-conflict detector's
# update policy and evidence; the SQLite update policy). The SQLite library choice is
# machine-local (no schema change for it).
# 0.7.94: v58 (tranche throughput and robustness: what a tranche's pilot gate counts and
# whether a clean pilot goes on, Plex outages and the post-write audits of a tranche, its retry
# round, the overlapped Plex tail and the preview's identity reuse of Full Auto, Cover Art
# Archive originals too large to decode and the cover-retry verification; rules (bz)-(cf); the
# research completion pass and the MusicBrainz 503 slow-down; approved twins' decisions; the
# release's album credit; the fingerprint identity check and alignment window; the
# contradictions audit's spelling and Various Artists authority).
# 0.7.93: v57 (how long a run waits for unreachable storage before it pauses, and whether the
# server resumes such a run when the storage answers again).
# 0.7.92: v56 (rules (bu)-(by): a soundtrack mix close to the album version, an album of the
# act's earlier themes, a single split between two acts, a hits collection's bonus disc, a
# soundtrack original and its re-recording; files whose decoded audio runs longer than their
# header, resuming runs after a restart, re-encoded and unavailable reviewed covers).
# 0.7.91: v55 (rules (ay)-(bn): research's album choice, the accompaniment credit, approved
# copies' contradictions; approved copies' fingerprints for unresolved rows, original-edition
# track positions, the Library's album spelling, the album title source; rules (bo)-(bt)).
# 0.7.90: v54 (rules (aa)-(an) and (ao)-(aw), the Various Artists split-repair scope and the
# duplicate re-audit's churn skips; generated text covers' text, the research share of the
# provider rate limiters, a tagger's identity the file's names contradict, approved credits in
# the Library's spelling).
# 0.7.89: v53 (Various Artists albums kept under Various Artists in Plex, the retained copy a
# removed duplicate's playlist entries go to).
# 0.7.88: v52 (the recovery limit proposed from the recovery volume, the limit sizing and the
# library coverage; the detailed duplicate-quality model, its factors and thresholds, and the
# audio-quality analysis).
# 0.7.87: v51 (split oversized duplicates components, the candidate artwork's Discogs sources
# and the A-side search, library.fingerprint.missing).
# 0.7.86: v50 (representative covers and the preferred cover size).
# 0.7.85: v49 (duplicate copies per format class, Discogs pins checked as the reviewer
# downloaded them).
# 0.7.84: v48 (rules (p)-(z)).
# 0.7.83: v47 (reviewed-cover minimum size, Discogs full-size covers and Full Auto's holds for
# fingerprint disagreement, header durations and placeholder titles).
# 0.7.82: v46 (the Plex check and tool-planned batches) above v45 (the tranche jobs' pilot),
# two schemas of one release. 0.7.79: v44 (the Discogs release proof and the credit model)
# above v43 (the accuracy engine); v42 is unused (0.7.78's mirror settings are machine-local).
# 0.7.78: v41 (operation runs and the research lane). 0.7.77: v40 (the release rules). 0.7.73:
# v39. v37 and v38 are 0.7.72's (scheduled update checks; the store-graphic album change flag).
LASTFM_DESKTOP_CONFIRMATION = (
    "Turn on Last.fm covers once in desktop Settings to review and confirm the API terms."
)

PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v119"
_V118_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v118"
_V117_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v117"
_V116_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v116"
_V115_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v115"
_V114_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v114"
_V113_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v113"
_V112_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v112"
_V111_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v111"
_V110_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v110"
_V109_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v109"
_V108_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v108"
_V107_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v107"
_V106_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v106"
_V105_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v105"
_V104_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v104"
_V103_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v103"
_V102_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v102"
_V101_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v101"
_V100_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v100"
_V99_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v99"
_V98_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v98"
_V97_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v97"
_V96_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v96"
_V95_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v95"
_V94_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v94"
_V93_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v93"
_V92_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v92"
_V91_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v91"
_V90_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v90"
_V89_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v89"
_V88_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v88"
_V87_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v87"
_V86_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v86"
_V85_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v85"
_V84_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v84"
_V83_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v83"
_V82_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v82"
_V81_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v81"
_V80_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v80"
_V79_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v79"
_V78_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v78"
_V77_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v77"
_V76_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v76"
_V75_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v75"
_V74_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v74"
_V73_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v73"
_V72_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v72"
_V71_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v71"
_V70_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v70"
_V69_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v69"
_V68_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v68"
_V67_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v67"
_V66_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v66"
_V65_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v65"
_V64_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v64"
_V63_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v63"
_V62_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v62"
_V61_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v61"
_V60_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v60"
_V59_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v59"
_V58_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v58"
_V57_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v57"
_V56_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v56"
_V55_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v55"
_V54_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v54"
_V53_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v53"
_V52_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v52"
_V51_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v51"
_V50_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v50"
_V49_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v49"
_V48_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v48"
_V47_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v47"
_V46_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v46"
_V45_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v45"
_V44_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v44"
_V43_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v43"
_V41_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v41"
_V40_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v40"
_V39_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v39"
_V38_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v38"
_V37_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v37"
_V36_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v36"
_V35_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v35"
_V34_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v34"
_V33_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v33"
_V32_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v32"
_V31_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v31"
_V30_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v30"
_V29_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v29"
_V28_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v28"
_V27_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v27"
_V26_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v26"
_V25_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v25"
_V24_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v24"
_V23_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v23"
_V22_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v22"
_V21_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v21"
_V20_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v20"
_V19_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v19"
_V18_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v18"
_V17_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v17"
_V16_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v16"
_V15_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v15"
_V14_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v14"
_V13_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v13"
_V12_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v12"
_V11_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v11"
_V10_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v10"
_V9_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v9"
_V8_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v8"
_V7_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v7"
_V6_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v6"
_V5_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v5"
_V4_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v4"
_V3_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v3"
_V2_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v2"
_V1_PROFILE_SCHEMA = "mp3-cleaner-settings-profile-v1"
# 0.9.10: more than every list at its longest takes together, so any settings that can be saved can
# be exported (64 KiB did not hold the two folder lists).
_MAXIMUM_PROFILE_BYTES = 2_097_152
V0838CXA_PROFILE_FIELDS: frozenset[str] = frozenset()
V0838CXA_MACHINE_LOCAL_FIELDS = frozenset(
    {
        "ai_research_report_model",
        "ai_cover_reading_model",
        "ai_evidence_lm_studio_url",
        "assistant_send_full_folder_paths",
        "ai_evidence_custom_input_price_usd",
        "ai_evidence_custom_output_price_usd",
        "ai_evidence_custom_free",
    }
)
_PRE_V83_MACHINE_LOCAL_FIELDS = frozenset(
    {
        "default_library_location",
        "fingerprint_executable",
        "acoustid_credential_ref",
        "backup_directory",
        "plex_enabled",
        "plex_server_url",
        "plex_credential_ref",
        "plex_library_key",
        "plex_windows_root",
        "plex_server_root",
        "fanarttv_credential_ref",
        "theaudiodb_credential_ref",
        "lastfm_credential_ref",
        "brave_search_credential_ref",
        "discogs_credential_ref",
        # 0.7.42: the ffmpeg used for lossless WAV/SHN conversion is a machine path too.
        "ffmpeg_executable",
        # 0.7.54: where the automation API publishes its tokens on this computer.
        "automation_token_file",
        "automation_playback_token_file",
        # 0.7.61: the duplicate-copies location priority names this library's folders.
        "duplicate_copies_location_priority",
        # 0.7.72: the GitHub token's keyring reference (update checks).
        "github_credential_ref",
        # 0.7.78: a self-hosted MusicBrainz mirror on this computer or network.
        "musicbrainz_mirror_url",
        "musicbrainz_mirror_requests_per_second",
        # 0.7.80: how long a read-only desktop's "Take over writing…" waits for this computer's
        # automation API server (to be idle, then to exit).
        "desktop_takeover_idle_seconds",
        "desktop_takeover_wait_minutes",
        # 0.7.93: how this computer's capacity checks measure its recovery volume.
        "recovery_usage_check",
        "recovery_usage_refresh_minutes",
        "recovery_usage_headroom_percent",
        # 0.7.95: which SQLite library this computer runs on (db/sqlite_library).
        "sqlite_library",
        # 0.7.96: local speech recognition uses this computer's installed packages and its
        # model cache.
        "content_speech_recognition",
        "content_speech_model",
        # 0.7.97: the speech add-on runs on this computer's processor or GPU.
        "content_speech_device",
        "content_speech_compute_type",
        "content_speech_cpu_threads",
        "content_speech_model_download",
        # 0.7.98: Plex's database folder as this computer reaches it (a share or a drive).
        "plex_database_folder",
        # The Assistant's endpoint and its OpenAI-compatible or Ollama model: a server this
        # computer reaches (often itself).
        "assistant_endpoint_url",
        "assistant_model",
        # 0.8.17: the cache-space banner's thresholds: the cache volume is this
        # computer's.
        "cache_space_warning_percent",
        "cache_space_danger_percent",
        # 0.8.20: whether a desktop starts the automation API server it drained
        # again when it closes (a program on this computer).
        "restart_drained_server_on_close",
        # 0.8.21: the genre repair's mirror folders are this computer's paths.
        "genre_restore_mirror_roots",
        # 0.8.33: the responsiveness monitor is a diagnostic of this computer.
        "responsiveness_monitor_enabled",
        "responsiveness_monitor_threshold_ms",
        # 0.8.35 (part QD): this computer's processor cores, memory and path to the share.
        "worker_processes",
        "nas_read_lanes",
        # 0.8.37 (part AI): the AI evidence's Ollama models and address are this computer's.
        "ai_research_report_ollama_model",
        "ai_cover_reading_ollama_model",
        "ai_evidence_ollama_url",
        # 0.8.37 (part RP): the Full decode check's parallel decodes and its share pacing.
        "decode_verify_workers",
        "decode_verify_share_pause_ms",
        # 0.8.37 (part QX): the folders the comparison with backup copies reads are this
        # computer's paths.
        "backup_compare_mirror_roots",
    }
)
V0838CXB_MACHINE_LOCAL_FIELDS = frozenset({"duplicate_copies_analysis_workers"})
_PRE_V84_MACHINE_LOCAL_FIELDS = (
    _PRE_V83_MACHINE_LOCAL_FIELDS | V0838CXA_MACHINE_LOCAL_FIELDS | V0838CXB_MACHINE_LOCAL_FIELDS
)
V0839CXE_MACHINE_LOCAL_FIELDS = frozenset({"intake_folders"})
V0839_MACHINE_LOCAL_FIELDS = V0839CXE_MACHINE_LOCAL_FIELDS
_PRE_V85_MACHINE_LOCAL_FIELDS = _PRE_V84_MACHINE_LOCAL_FIELDS | V0839_MACHINE_LOCAL_FIELDS
V0840CXI_MACHINE_LOCAL_FIELDS: frozenset[str] = frozenset()
V0840CXN_MACHINE_LOCAL_FIELDS: frozenset[str] = frozenset()
_V88_MACHINE_LOCAL_FIELDS = (
    _PRE_V85_MACHINE_LOCAL_FIELDS | V0840CXI_MACHINE_LOCAL_FIELDS | V0840CXN_MACHINE_LOCAL_FIELDS
)
V0844CV_MACHINE_LOCAL_FIELDS = frozenset({"conversion_workers"})
_V92_MACHINE_LOCAL_FIELDS = _V88_MACHINE_LOCAL_FIELDS | V0844CV_MACHINE_LOCAL_FIELDS
V0848MS_MACHINE_LOCAL_FIELDS = frozenset(
    {
        "media_server_jellyfin",
        "media_server_emby",
        "media_server_navidrome",
        "media_server_lidarr",
    }
)
_V96_MACHINE_LOCAL_FIELDS = _V92_MACHINE_LOCAL_FIELDS | V0848MS_MACHINE_LOCAL_FIELDS
_V97_MOOD_MACHINE_LOCAL_FIELDS = frozenset({"mood_analysis_enabled", "mood_model_directory"})
MOOD_REVIEW_MACHINE_LOCAL_FIELDS = frozenset({"mood_review_low_confidence"})
MOOD_MACHINE_LOCAL_FIELDS = _V97_MOOD_MACHINE_LOCAL_FIELDS | MOOD_REVIEW_MACHINE_LOCAL_FIELDS
LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS = frozenset({"local_removal_destination"})
_V97_MACHINE_LOCAL_FIELDS = (
    _V96_MACHINE_LOCAL_FIELDS | _V97_MOOD_MACHINE_LOCAL_FIELDS | LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
)
_V98_MACHINE_LOCAL_FIELDS = _V97_MACHINE_LOCAL_FIELDS
V0854_PLAYLIST_MACHINE_LOCAL_FIELDS = frozenset({"plex_playlist_refresh_existing"})
ARTIST_IMAGE_MACHINE_LOCAL_FIELDS = frozenset({"artwork_allow_artist_images_without_licence"})
V0854_MACHINE_LOCAL_FIELDS = V0854_PLAYLIST_MACHINE_LOCAL_FIELDS | ARTIST_IMAGE_MACHINE_LOCAL_FIELDS
_V100_MACHINE_LOCAL_FIELDS = _V98_MACHINE_LOCAL_FIELDS | V0854_MACHINE_LOCAL_FIELDS
LIBRARY_VIEW_MACHINE_LOCAL_FIELDS = frozenset(
    {"library_track_details_open", "library_track_cover_thumbnails"}
)
_PROFILE_MACHINE_LOCAL_FIELDS = _V100_MACHINE_LOCAL_FIELDS | MOOD_REVIEW_MACHINE_LOCAL_FIELDS
# The display preferences 0.8.58 kept on this computer (a v101 profile's list).
_V101_LOCAL_DISPLAY_FIELDS = frozenset(
    {
        "home_show_approval_pace",
        "duplicate_copies_compact_threshold",
        "review_k_key",
        "review_start_state",
    }
)
# 0.8.59: how long Running and next lists an interrupted run (home_interrupted_run_days).
V0859_RUNNING_LOCAL_DISPLAY_FIELDS = frozenset({"home_interrupted_run_days"})
# 0.8.59 (T0945): what the approval pace on Home and in Review counts (how many decisions or bulk
# actions it needs, the break that ends a stretch, and the days it looks back).
V0859_REVIEW_PACE_LOCAL_DISPLAY_FIELDS = frozenset(
    {
        "review_pace_min_decisions",
        "review_pace_min_bulk_actions",
        "review_pace_break_seconds",
        "review_pace_window_days",
    }
)
V0859_LOCAL_DISPLAY_FIELDS = (
    V0859_RUNNING_LOCAL_DISPLAY_FIELDS | V0859_REVIEW_PACE_LOCAL_DISPLAY_FIELDS
)
# 0.8.60 (T0925): whether Library's details pane is open and the track list shows covers.
V0860_LOCAL_DISPLAY_FIELDS = LIBRARY_VIEW_MACHINE_LOCAL_FIELDS
_LOCAL_DISPLAY_FIELDS = (
    _V101_LOCAL_DISPLAY_FIELDS | V0859_LOCAL_DISPLAY_FIELDS | V0860_LOCAL_DISPLAY_FIELDS
)
# 0.8.60 (T0954): how long setup keeps a stopped download's saved bytes is this
# computer's.
V0860_INSTALLER_MACHINE_LOCAL_FIELDS = frozenset({"installer_download_retention_days"})
# 0.8.60 (T0912): the AudD pilot's choice, per-lookup quote and spending limit are this
# computer's (desktop Settings confirms them; a profile never carries a spending consent).
V0860_RECOGNITION_MACHINE_LOCAL_FIELDS = AUDD_DESKTOP_CONSENT_FIELDS
# 0.8.60 (T0951): whether research reads Last.fm tags as genre evidence is this
# computer's (a personal-use opt-in; it never travels in a profile).
V0860_LASTFM_MACHINE_LOCAL_FIELDS = frozenset({"genre_lastfm_tags"})
# Every machine-local setting 0.8.60 adds. The published preserved_on_import list stays the
# v101 and v102 one (_PROFILE_MACHINE_LOCAL_FIELDS): these are kept on import all the same.
V0860_MACHINE_LOCAL_FIELDS = (
    V0860_INSTALLER_MACHINE_LOCAL_FIELDS
    | V0860_RECOGNITION_MACHINE_LOCAL_FIELDS
    | V0860_LASTFM_MACHINE_LOCAL_FIELDS
)
# 0.8.62 (T0913): Review in a browser adds no portable setting. Every one of its settings is
# this computer's (a profile can neither turn the browser on nor grant it decisions or job
# controls); importing a profile keeps this computer's values.
V0862_BROWSER_REVIEW_PROFILE_FIELDS: frozenset[str] = frozenset()
V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS = frozenset(
    {
        "browser_review_mode",
        "browser_review_port",
        "browser_review_session_hours",
        "browser_review_idle_minutes",
        "browser_review_job_controls",
        "browser_review_single_key_shortcuts",
        "browser_review_cover_thumbnails",
        "browser_review_full_paths",
        "browser_review_apply_enabled",
        "browser_review_apply_verification",
        "browser_review_apply_preview_minutes",
        "browser_review_apply_verified_minutes",
    }
)
# 0.8.62 (plugins that propose): whether plugins may run, where they are unpacked, developer
# mode, whether automation may install them, and the time, memory and processor share a batch
# gets are this computer's (plugins are installed per computer; a profile never turns plugins
# on).
V0862_PLUGINS_MACHINE_LOCAL_FIELDS = frozenset(
    {
        "plugins_allowed",
        "plugin_folder",
        "plugins_developer_mode",
        "plugin_automation_installs",
        "plugin_batch_time_limit_seconds",
        "plugin_memory_limit_mb",
        "plugin_cpu_limit_percent",
    }
)
# Every machine-local setting 0.8.62 adds (kept on import like 0.8.60's).
V0862_MACHINE_LOCAL_FIELDS = (
    V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS | V0862_PLUGINS_MACHINE_LOCAL_FIELDS
)
# 0.8.63 (JRiver Media Center and Kodi, phase 1): the JRiver connection, the Kodi devices and
# the media servers' trusted certificates are this computer's, like the other media server
# connections (V0848MS). The published preserved_on_import list stays the same: they are kept
# on import all the same.
V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS = frozenset(
    {"media_server_jriver", "media_server_trusted_certificates", "media_server_kodi"}
)
# 0.8.64: whose Plex plays the genre charts count names an account of this computer's Plex
# server, so it is this computer's. No profile version: a profile never carries it.
V0864_PLEX_PLAYS_MACHINE_LOCAL_FIELDS = frozenset({"genres_over_time_plays_account"})
# Permission to risk history belongs to this computer's server mappings only.
V0869_SERVER_HISTORY_MACHINE_LOCAL_FIELDS = frozenset({"full_auto_media_server_history"})
V0910_CUE_MACHINE_LOCAL_FIELDS = frozenset({"full_auto_cue_sheets"})
# 0.9.11: a recipe on new songs writes by itself, with a recipe and a folder of this computer. And
# no profile may switch on, unseen, that an enhanced song replaces its original.
# A profile must never remove or raise the ceiling on this computer's paid services.
V0911_BUDGET_MACHINE_LOCAL_FIELDS = frozenset({"ai_evidence_monthly_ceiling_usd"})
V0911_SOUND_MACHINE_LOCAL_FIELDS = frozenset(
    {
        "sound_enhanced_may_replace",
        "sound_new_songs",
        "sound_new_songs_folder",
        "sound_new_songs_recipe",
    }
)
V0911_FOLDER_TRUST_MACHINE_LOCAL_FIELDS = frozenset({"trusted_tag_folders"})
V0911_RECOVERY_MACHINE_LOCAL_FIELDS = frozenset({"secondary_recovery_directory"})
V0913_INBOX_MACHINE_LOCAL_FIELDS = frozenset(
    {"intake_playlist", "intake_playlist_programs", "intake_playlist_folder"}
)
_MACHINE_LOCAL_FIELDS = (
    V0913_INBOX_MACHINE_LOCAL_FIELDS
    | V0911_RECOVERY_MACHINE_LOCAL_FIELDS
    | _PROFILE_MACHINE_LOCAL_FIELDS
    | _LOCAL_DISPLAY_FIELDS
    | V0860_MACHINE_LOCAL_FIELDS
    | V0862_MACHINE_LOCAL_FIELDS
    | V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS
    | V0864_PLEX_PLAYS_MACHINE_LOCAL_FIELDS
    | V0869_SERVER_HISTORY_MACHINE_LOCAL_FIELDS
    | V0910_CUE_MACHINE_LOCAL_FIELDS
    | V0911_SOUND_MACHINE_LOCAL_FIELDS
    | V0911_FOLDER_TRUST_MACHINE_LOCAL_FIELDS
    | V0911_BUDGET_MACHINE_LOCAL_FIELDS
)
# 0.8.37 (part AI): the AI evidence's Ollama models and address are this computer's.
V0837AI_MACHINE_LOCAL_FIELDS = frozenset(
    {"ai_research_report_ollama_model", "ai_cover_reading_ollama_model", "ai_evidence_ollama_url"}
)
# 0.8.37 (part RP): the Full decode check's parallel decodes and share pacing are this computer's.
V0837RP_MACHINE_LOCAL_FIELDS = frozenset({"decode_verify_workers", "decode_verify_share_pause_ms"})
# 0.8.37 (part QX): the comparison's mirror folders are this computer's.
V0837QX_MACHINE_LOCAL_FIELDS = frozenset({"backup_compare_mirror_roots"})
# One v82 for the 0.8.37 parts: the machine-local settings they added.
V0837_MACHINE_LOCAL_FIELDS = (
    V0837AI_MACHINE_LOCAL_FIELDS | V0837RP_MACHINE_LOCAL_FIELDS | V0837QX_MACHINE_LOCAL_FIELDS
)
# The machine-local list every profile of 0.8.35 and 0.8.36 recorded as preserved_on_import.
_PRE_V0837_MACHINE_LOCAL_FIELDS = _PRE_V83_MACHINE_LOCAL_FIELDS - V0837_MACHINE_LOCAL_FIELDS
# 0.8.35 (part QD): the worker processes and the share's read lanes are this computer's.
V0835D_MACHINE_LOCAL_FIELDS = frozenset({"worker_processes", "nas_read_lanes"})
# The machine-local list every profile of 0.8.33 and 0.8.34 recorded as preserved_on_import.
_PRE_PARALLEL_MACHINE_LOCAL_FIELDS = _PRE_V0837_MACHINE_LOCAL_FIELDS - V0835D_MACHINE_LOCAL_FIELDS
# 0.8.33: the responsiveness monitor and its threshold are this computer's.
V0833B_MACHINE_LOCAL_FIELDS = frozenset(
    {"responsiveness_monitor_enabled", "responsiveness_monitor_threshold_ms"}
)
# The machine-local list every profile from 0.8.21 to 0.8.32 recorded as preserved_on_import.
_PRE_RESPONSIVENESS_MACHINE_LOCAL_FIELDS = (
    _PRE_PARALLEL_MACHINE_LOCAL_FIELDS - V0833B_MACHINE_LOCAL_FIELDS
)
# 0.8.21: the genre repair's mirror folders are this computer's.
V08XP2_MACHINE_LOCAL_FIELDS = frozenset({"genre_restore_mirror_roots"})
# The machine-local list every profile of 0.8.20 recorded as preserved_on_import.
_PRE_GENRE_MIRROR_MACHINE_LOCAL_FIELDS = (
    _PRE_RESPONSIVENESS_MACHINE_LOCAL_FIELDS - V08XP2_MACHINE_LOCAL_FIELDS
)
# 0.8.20: whether the drained automation API server is started again when
# the desktop closes is this computer's.
V08XO_MACHINE_LOCAL_FIELDS = frozenset({"restart_drained_server_on_close"})
# The machine-local list every profile from 0.8.17 to 0.8.19 recorded as preserved_on_import.
_PRE_SERVER_RESTART_MACHINE_LOCAL_FIELDS = (
    _PRE_GENRE_MIRROR_MACHINE_LOCAL_FIELDS - V08XO_MACHINE_LOCAL_FIELDS
)
# 0.8.17: the cache-space banner's warning and danger thresholds are this computer's.
V08XK_MACHINE_LOCAL_FIELDS = frozenset(
    {"cache_space_warning_percent", "cache_space_danger_percent"}
)
# The machine-local list every profile from 0.8.7 to 0.8.16 recorded as preserved_on_import.
_PRE_CACHE_SPACE_MACHINE_LOCAL_FIELDS = (
    _PRE_SERVER_RESTART_MACHINE_LOCAL_FIELDS - V08XK_MACHINE_LOCAL_FIELDS
)
# 0.8.7 (the Assistant): its endpoint and its model name are this computer's.
V08XI_MACHINE_LOCAL_FIELDS = frozenset({"assistant_endpoint_url", "assistant_model"})
# The machine-local list every profile from 0.7.98 to 0.8.6 recorded as preserved_on_import.
_PRE_ASSISTANT_MACHINE_LOCAL_FIELDS = (
    _PRE_CACHE_SPACE_MACHINE_LOCAL_FIELDS - V08XI_MACHINE_LOCAL_FIELDS
)
# 0.7.98: Plex's database folder is a path of this computer.
V0798B_MACHINE_LOCAL_FIELDS = frozenset({"plex_database_folder"})
# The machine-local list every profile of 0.7.97 recorded as preserved_on_import.
_PRE_PLEX_DATABASE_MACHINE_LOCAL_FIELDS = (
    _PRE_ASSISTANT_MACHINE_LOCAL_FIELDS - V0798B_MACHINE_LOCAL_FIELDS
)
# 0.7.97: the speech add-on's device, compute type, threads and download policy are this
# computer's.
V0797B_MACHINE_LOCAL_FIELDS = frozenset(
    {
        "content_speech_device",
        "content_speech_compute_type",
        "content_speech_cpu_threads",
        "content_speech_model_download",
    }
)
# The machine-local list every profile of 0.7.96 recorded as preserved_on_import.
_PRE_SPEECH_ADDON_MACHINE_LOCAL_FIELDS = (
    _PRE_PLEX_DATABASE_MACHINE_LOCAL_FIELDS - V0797B_MACHINE_LOCAL_FIELDS
)
# 0.7.96: local speech recognition is this computer's (its packages and model cache).
V0796B_MACHINE_LOCAL_FIELDS = frozenset({"content_speech_recognition", "content_speech_model"})
# The machine-local list every profile of 0.7.95 recorded as preserved_on_import.
_PRE_SPEECH_MACHINE_LOCAL_FIELDS = (
    _PRE_SPEECH_ADDON_MACHINE_LOCAL_FIELDS - V0796B_MACHINE_LOCAL_FIELDS
)
# 0.7.95: the SQLite library choice is this computer's (its installation and its packages).
V0795_MACHINE_LOCAL_FIELDS = frozenset({"sqlite_library"})
# The machine-local list every profile from 0.7.93 to 0.7.94 recorded as preserved_on_import.
_PRE_SQLITE_LIBRARY_MACHINE_LOCAL_FIELDS = (
    _PRE_SPEECH_MACHINE_LOCAL_FIELDS - V0795_MACHINE_LOCAL_FIELDS
)
# 0.7.93: the recovery usage checks time this computer's recovery volume.
V0793_MACHINE_LOCAL_FIELDS = frozenset(
    {"recovery_usage_check", "recovery_usage_refresh_minutes", "recovery_usage_headroom_percent"}
)
# The machine-local list every profile from 0.7.80 to 0.7.92 recorded as preserved_on_import.
_PRE_RECOVERY_USAGE_MACHINE_LOCAL_FIELDS = (
    _PRE_SQLITE_LIBRARY_MACHINE_LOCAL_FIELDS - V0793_MACHINE_LOCAL_FIELDS
)
# 0.7.80: the read-only desktop's take-over times are this computer's.
V0780_MACHINE_LOCAL_FIELDS = frozenset(
    {"desktop_takeover_idle_seconds", "desktop_takeover_wait_minutes"}
)
# The machine-local list profiles of 0.7.78 and 0.7.79 recorded as preserved_on_import.
# Adding a machine-local field changes no portable field, so the schema stays; such a profile is
# accepted with either list.
_PRE_TAKEOVER_MACHINE_LOCAL_FIELDS = (
    _PRE_RECOVERY_USAGE_MACHINE_LOCAL_FIELDS - V0780_MACHINE_LOCAL_FIELDS
)
# The machine-local list every profile from the GitHub token (0.7.72) to 0.7.77 (before the
# mirror settings of 0.7.78) recorded as preserved_on_import.
_PRE_MIRROR_MACHINE_LOCAL_FIELDS = _PRE_TAKEOVER_MACHINE_LOCAL_FIELDS - {
    "musicbrainz_mirror_url",
    "musicbrainz_mirror_requests_per_second",
}
# The machine-local list every profile before the GitHub token (0.7.72) recorded as
# preserved_on_import (v26 to the current schema).
_PRE_GITHUB_MACHINE_LOCAL_FIELDS = _PRE_MIRROR_MACHINE_LOCAL_FIELDS - {"github_credential_ref"}
# The machine-local list v19-v25 profiles recorded as preserved_on_import.
_V25_MACHINE_LOCAL_FIELDS = _PRE_GITHUB_MACHINE_LOCAL_FIELDS - {
    "duplicate_copies_location_priority"
}
# The machine-local list v16-v18 profiles recorded as preserved_on_import.
_V18_MACHINE_LOCAL_FIELDS = _V25_MACHINE_LOCAL_FIELDS - {
    "automation_token_file",
    "automation_playback_token_file",
}
# The machine-local list v15 and earlier profiles recorded as preserved_on_import.
_V15_MACHINE_LOCAL_FIELDS = _V18_MACHINE_LOCAL_FIELDS - {"ffmpeg_executable"}
# 0.8.61 (part stuck-apply): how long a step of the checks before an Apply may go without
# progress. Part of v104 (V0861_PROFILE_FIELDS).
V0861_STUCK_APPLY_PROFILE_FIELDS = frozenset({"apply_checks_stall_minutes"})
# 0.8.61 (part playlist-index): whether a move or rename finds playlists with the playlist index,
# and after how many days the index lists every folder again. Part of v104 likewise.
V0861_PLAYLIST_INDEX_PROFILE_FIELDS = frozenset(
    {"playlist_index_enabled", "playlist_index_full_listing_days"}
)
# 0.8.63 (JRiver Media Center and Kodi, phase 1): their behaviour choices. Part of v106
# (V0863_PROFILE_FIELDS); the connections and certificates stay machine-local.
V0863_MEDIA_SERVERS_PROFILE_FIELDS = frozenset(
    {
        "jriver_update_mode",
        "jriver_moved_files",
        "media_server_history_copy",
        "media_server_request_pace",
        "kodi_update_mode",
        "kodi_scan_old_folders",
        "kodi_carry_history",
        "kodi_rating_field",
        "kodi_clean",
        "kodi_refresh_covers",
    }
)
# 0.8.64 (JRiver phase 2): what a carry gives and what becomes of a removed copy's old entry,
# portable like the 0.8.63 set; one of V0864_PROFILE_FIELDS' topics (v107).
V0864_JRIVER_PROFILE_FIELDS = frozenset(
    {"jriver_history_to_carry", "jriver_own_fields", "jriver_old_entries"}
)
_PORTABLE_FIELDS = tuple(
    field for field in UserSettings.model_fields if field not in _MACHINE_LOCAL_FIELDS
)
# 0.7.71: the settings that made logic decisions selectable. v35 profiles (0.7.70)
# predate them and name 0.7.70's reviewer_decision_stale_holds, which 0.7.71 replaced by
# reviewer_decision_stale_route (see _retired_profile_values).
V0771A_PROFILE_FIELDS = frozenset(
    {
        "artwork_discogs_single_requests",
        "artwork_discogs_single_eps",
        "artwork_discogs_single_offer_reissues",
        "artwork_discogs_single_offer_undated",
        "artwork_discogs_single_year_window",
        "artwork_discogs_single_countries",
        "full_auto_store_graphic_cover",
        "reviewer_decision_stale_route",
        "reviewer_decision_pending_attention",
        "full_auto_keep_live_remix_sources",
        "full_auto_album_folder_min_tracks",
        "plex_merge_sync_album_splits",
    }
)
# 0.7.73: the album-choice rules' settings (docs/album-choice-rules.md). v38 profiles (0.7.72)
# predate them.
V0773_PROFILE_FIELDS = frozenset(
    {
        "album_choice_single_later_album",
        "album_choice_much_later_album_years",
        "album_choice_va_original_later_album",
        "album_choice_bonus_track_album",
        "album_choice_late_edition_years",
        "album_choice_duet_album",
        "album_choice_hits_collection_debut",
        "album_choice_hits_collection_album",
        "album_choice_b_side_before_soundtrack",
        "album_choice_lead_single_before_soundtrack",
        "album_choice_artist_soundtrack",
        "album_choice_composer_soundtrack_artist",
        "album_choice_archival_score",
        "album_choice_archival_score_years",
        "album_choice_several_name_soundtrack_artist",
        "album_choice_mixed_credit_soundtrack",
        "album_choice_edit_album",
        "full_auto_single_only_automatic_last_year",
    }
)
# 0.7.77: rules (j)-(o), the release ranking and Full Auto's identity checks, each a setting
# (docs/album-choice-rules.md). v39 profiles (0.7.73-0.7.76) predate them.
V0777_PROFILE_FIELDS = frozenset(
    {
        "album_choice_single_before_hits_collection",
        "album_choice_collection_new_recording",
        "album_choice_film_composer_soundtrack_artist",
        "album_choice_artist_credited_compilation",
        "album_choice_single_title_clash",
        "album_choice_ep_later_album",
        "album_choice_flagged_release_rank",
        "album_choice_other_act_recording",
        "full_auto_proposal_without_release",
        "written_twin_checks",
        "album_artist_featured_credit",
        "full_auto_album_artist_variant",
        "full_auto_identity_mismatch",
    }
)
# 0.7.78: the research lane beside writes and the operation runs' retention. v40 profiles
# (0.7.77) predate them.
V0778A_PROFILE_FIELDS = frozenset({"research_lane_concurrent", "operation_run_retention_days"})
# 0.7.79: the accuracy engine's settings (docs/album-choice-rules.md). v41 profiles
# (0.7.78) and older predate them; v43 profiles hold them.
V0779A_PROFILE_FIELDS = frozenset(
    {
        "album_choice_earliest_release",
        "album_choice_earliest_release_lookups",
        "album_choice_earliest_release_lead",
        "album_choice_negative_marker_routing",
        "album_choice_version_identity",
        "album_choice_version_tolerance_seconds",
        "album_choice_fingerprint_identity",
    }
)
# 0.7.79: the Discogs release proof and the performer/composer credit model, each a setting
# (docs/album-choice-rules.md). v43 profiles (the accuracy engine's interim schema) predate
# them.
V0779B_PROFILE_FIELDS = frozenset(
    {
        "discogs_release_proof",
        "discogs_release_proof_last_year",
        "discogs_release_proof_78s_any_year",
        "discogs_release_proof_full_auto",
        "discogs_release_proof_requests",
        "discogs_release_proof_length_tolerance_seconds",
        "discogs_release_proof_albums",
        "discogs_release_proof_alternatives",
        "discogs_release_proof_cover",
        "credit_model_composer_artist",
        "credit_model_classical_artist",
        "credit_model_composer_field",
        "credit_model_full_auto",
        "credit_model_work_lookups",
        "credit_model_length_tolerance_seconds",
        "credit_model_composer_names",
    }
)
# 0.7.82: the tranche jobs' pilot size and gate threshold.
# v44 profiles (0.7.79, 0.7.80) predate them; v45 profiles hold them (v46 too).
V0782A_PROFILE_FIELDS = frozenset({"tranche_pilot_size", "tranche_gate_max_failures"})
# 0.7.82: the Plex check and tool-planned batches. v44 profiles (0.7.79, 0.7.80) and v45
# profiles (an interim 0.7.82 schema) predate them.
V0782B_PROFILE_FIELDS = frozenset(
    {
        "plex_check_artwork",
        "plex_check_follow_renames",
        "plex_check_va_originals_correct",
        "plex_check_misfile_similarity",
        "plex_check_album_siblings",
        "plex_check_resync_batch_size",
        "plex_check_resync_pause_seconds",
        "plex_check_resync_max_paths",
        "plex_check_resync_not_in_plex",
        "plex_check_resync_verify",
        "full_auto_batch_size",
        "duplicates_batch_max_groups",
        "duplicates_batch_max_files",
        "recovery_restore_batch_size",
        "recovery_restore_whole_albums",
        "recovery_restore_plex_sync",
        "batch_skip_standing_refusals",
        "batch_refusal_memory_days",
        "batch_failure_policy",
    }
)
# 0.7.83: the reviewed-cover minimum size, Discogs full-size covers and Full Auto's holds for
# fingerprint disagreement, header durations and placeholder titles. v46 profiles (0.7.82)
# and older predate them.
V0783_PROFILE_FIELDS = frozenset(
    {
        "reviewed_cover_min_pixels",
        "reviewed_cover_discogs_full_size",
        "full_auto_fingerprint_disagrees_release",
        "full_auto_unreliable_header_duration",
        "full_auto_placeholder_title",
    }
)
# 0.7.84: rules (p)-(z), the album-choice rules for editions, soundtracks and collections. v47
# profiles (0.7.83) and older predate them.
V0784_PROFILE_FIELDS = frozenset(
    {
        "album_choice_edition_only_release",
        "album_choice_same_day_single_soundtrack",
        "album_choice_single_much_later_album",
        "album_choice_band_credit",
        "album_choice_duet_without_primary_album",
        "album_choice_longer_take",
        "album_choice_collection_remix",
        "album_choice_promo_release",
        "album_choice_split_soundtrack",
        "album_choice_repackage_release",
    }
)
# 0.7.90: rules (aa)-(an), each a selectable setting with an explanation, the Various Artists
# split-repair scope and the duplicate re-audit's churn skips. v53 profiles (0.7.89) and older
# predate them.
V0790A_PROFILE_FIELDS = frozenset(
    {
        "album_choice_debut_best_of_album",
        "album_choice_name_tag_artist_conflict",
        "album_choice_duet_credit_order",
        "album_choice_regional_title",
        "album_choice_retitled_reissue",
        "album_choice_charity_ensemble",
        "album_choice_charity_ensemble_names",
        "album_choice_va_soundtrack_lead_act",
        "album_choice_duet_credited_artist_album",
        "album_choice_va_original_album_edition",
        "album_choice_date_source_order",
        "album_choice_unordered_single_soundtrack",
        "album_choice_concept_album",
        "artist_name_preferred_spellings",
        "artwork_original_country_front",
        "plex_various_artists_split_repair_scope",
        "plex_various_artists_convention_albums",
        "duplicate_reaudit_skip_tie_break_swaps",
        "duplicate_reaudit_skip_truncated_frame_only",
        # Rules (ao)-(aw).
        "album_choice_same_day_duet_albums",
        "album_choice_solo_single_band_tag",
        "album_choice_uncontradicted_precise_date",
        "album_choice_library_fingerprint_identity",
        "album_choice_regional_twin_title",
        "reviewed_cover_replace_on",
    }
)
# 0.7.91: rules (ay)-(bn) and (bo)-(bt), approved copies' fingerprints, original-edition track
# positions, the Library's album spelling and the album title source. v54 profiles (0.7.90)
# and older predate them.
V0791_PROFILE_FIELDS = frozenset(
    {
        "album_choice_unordered_single_hits_collection",
        "album_choice_later_main_edition_date",
        "album_choice_machine_renamed_file_name",
        "album_choice_instrumental_file_name",
        "album_choice_credited_name",
        "album_choice_showcase_group_album",
        "album_choice_debut_edition_country",
        "album_choice_new_mix_rerelease",
        "album_choice_va_library_copy_evidence",
        "album_choice_unordered_single_compilation",
        "album_choice_debut_singles_collection",
        "album_choice_album_before_single",
        "album_choice_reissue_only_catalog_date",
        "album_artist_accompaniment_credit",
        "approved_copy_contradictions",
        # Approved copies' fingerprints, original-edition positions, the Library's album spelling.
        "album_choice_library_fingerprint_holds",
        "album_choice_track_position_edition",
        "approved_album_spelling",
        # The album title source and the original before research's later takes.
        "album_title_source",
        "album_choice_tag_year_original",
        # Rules (bo)-(bt).
        "album_choice_title_song_soundtrack",
        "album_choice_soundtrack_edit_single",
        "album_choice_studio_cast_album",
        "album_choice_edit_b_side_parent",
        "album_choice_long_version",
        "album_choice_classical_va_copy",
    }
)
# 0.7.94: tranche throughput and robustness (pilot gates that stop for cover attention, Plex
# outages during a tranche, retry rounds, the Plex tail and repeated hashing that slow the
# writes), Cover Art Archive originals too large to decode and wrong sleeves left by cover
# retries. v57 profiles (0.7.93) and older predate them.
V0794A_PROFILE_FIELDS = frozenset(
    {
        "tranche_gate_counts",
        "tranche_pilot_auto_continue",
        "tranche_plex_outage",
        "tranche_post_write_audits",
        "tranche_retry_round",
        "full_auto_plex_tail",
        "full_auto_preview_identity_reuse",
        "reviewed_cover_caa_large_original",
        "cover_retry_verification",
    }
)
# 0.7.98: a removed duplicate's user data. v61 profiles (0.7.97) and older
# predate them.
V0798A_PROFILE_FIELDS = frozenset(
    {
        "duplicate_copies_carry_user_data",
        "duplicate_copies_user_data_target",
        "duplicate_copies_user_data_rating",
        "duplicate_copies_user_data_play_counts",
        "duplicate_copies_user_data_tags",
        "duplicate_copies_user_data_file_frames",
    }
)
# 0.7.97: the write path and accuracy. v60 profiles (0.7.96) and older
# predate them.
V0797A_PROFILE_FIELDS = frozenset(
    {
        "manual_value_convergence",
        "album_artist_convergence_scope",
        "album_artist_convergence_spelling",
        "frames_only_backup",
        "title_repeat_suffix",
        "tranche_source_checks",
        "fingerprint_decode_fallback",
        "tranche_damaged_source_report",
        "write_display_only_spelling",
        "tranche_filename_collisions",
        "approval_conflict_seconds",
        "album_date_film_premiere",
        "fingerprint_window_compare",
        "stereo_rerecording_signal",
        "stereo_era_first_year",
    }
)
# 0.7.96: rules (cv)-(dg) and the contradictions audit's release facts and aligned identity.
# v59 profiles (0.7.95) and older predate them.
V0796A_PROFILE_FIELDS = frozenset(
    {
        "album_choice_length_fingerprint_identity",
        "album_choice_long_version_lp",
        "album_choice_near_match_remix_title",
        "album_choice_independent_debut",
        "album_choice_reissue_soundtrack_song",
        "album_choice_remaster_outtake_date",
        "album_title_original_edition",
        "album_choice_implausible_musicbrainz_date",
        "album_choice_same_month_composer_soundtrack",
        "approved_contradictions_evidence",
        "approved_contradictions_identity",
        "approved_copy_album_rips",
        "approved_longer_copy_no_fingerprint",
        "approved_regional_twins",
        "duplicate_copies_quality_remaster",
        # A candidate approval of the act's own album over a raw Various Artists.
        "album_artist_various_on_artist_album",
    }
)
# 0.7.96: rules (cn)-(cu) (non-music content), clearing fields in values rows, short clips'
# fingerprints, representative-cover keywords and same-name acts, Plex regrouping after tag
# writes. v59 profiles (0.7.95) and older predate them.
V0796B_PROFILE_FIELDS = frozenset(
    {
        "content_class_detection",
        "content_grouping_shape",
        "content_grouping_min_clips",
        "content_grouping_date",
        "content_comedy_genre",
        "content_unidentified_artist",
        "content_no_artist_credit",
        "content_personal_recordings",
        "content_clip_credit",
        "reviewer_values_clear",
        "fingerprint_short_clip_containment",
        "fingerprint_too_short",
        "representative_cover_keyword_overrides",
        "representative_cover_same_name_acts",
        "plex_regroup_after_write",
        "plex_regroup_missing_album",
        "plex_regroup_scope",
        "plex_regroup_ignored_tags",
        "plex_post_scan_sweep",
        "stale_frames_rewrite_consolidate",
    }
)
# 0.7.96: the Plex tail of a batch (the per-track Plex time of small tranches), reviewed
# covers from the store, the hold memory, artwork discovery during a cooldown, research beside
# writes and the Deep Research lanes. v59 profiles (0.7.95) and older predate them.
V0796C_PROFILE_FIELDS = frozenset(
    {
        "tranche_plex_rechecks",
        "plex_recheck_delay_seconds",
        "plex_artist_wait",
        "plex_retry_kept_differences",
        "plex_poster_upload",
        "full_auto_reviewed_cover_resolution",
        "research_skip_known_holds",
        "artwork_discover_cooldown",
        "research_lane_conflict",
        "processing_lanes_deep_research",
    }
)
# 0.7.95: rules (cg) and (ch), the rule-conflict detector and the SQLite update policy. v58
# profiles (0.7.94) and older predate them.
V0795_PROFILE_FIELDS = frozenset(
    {
        "artist_name_release_billing",
        "album_choice_edition_recording",
        # Rules (cj)-(cm).
        "album_choice_radio_edit_recording",
        "album_artist_joint_album",
        "album_write_original_frames",
        "representative_cover_tie_in",
        "rule_conflict_updates",
        "rule_conflict_evidence",
        "sqlite_auto_update",
    }
)
# 0.7.94: rules (bz)-(cf), approved twins' decisions, album credits and positions, the
# fingerprint identity check and alignment, the research completion pass and the circuit
# breaker, the contradictions audit's spelling and Various Artists authority. v57 profiles
# (0.7.93) and older predate them.
V0794B_PROFILE_FIELDS = frozenset(
    {
        "album_choice_demo_album",
        "album_choice_score_cue_soundtrack",
        "album_choice_bbc_session_soundtrack",
        "album_choice_remix_album",
        "album_choice_radio_edit_collection",
        "album_choice_foreign_edition_album",
        "album_choice_bonus_disc_b_side",
        # Approved twins' decisions.
        "album_choice_twin_decision_lead",
        "album_choice_twin_precise_date",
        # The release's album credit and ambiguous positions.
        "album_artist_joint_track_credit",
        "album_choice_track_position_ambiguous",
        # The fingerprint identity check and the alignment window.
        "identity_fingerprint_conflict",
        "fingerprint_alignment_max_seconds",
        # The research completion pass, the MusicBrainz 503 slow-down, the circuit breaker.
        "deep_research_complete_deferred",
        "deep_research_completion_wait_seconds",
        "deep_research_outage_wait_seconds",
        "musicbrainz_503_backoff",
        "breaker_failure_threshold",
        "breaker_max_cooldown_seconds",
        # The approved_contradictions audit's authority and the spelling splits audit.
        "approved_contradictions_spelling",
        "approved_contradictions_va_authority",
        "spelling_splits_authority",
        # Artwork discovery: a Various Artists album master of the album's year.
        "artwork_discogs_various_artists_master",
    }
)
# 0.7.93: storage outages (a short NAS outage must not fail items or call sources
# unrecoverable that answer again minutes later). v56 profiles (0.7.92) and older predate
# them.
V0793_PROFILE_FIELDS = frozenset(
    {
        "source_outage_wait_seconds",
        "operation_runs_resume_after_outage",
    }
)
# 0.7.92: rules (bu)-(by), long decoded audio, resuming runs after a restart, and re-encoded
# and unavailable reviewed covers. v55 profiles (0.7.91) and older predate them.
V0792_PROFILE_FIELDS = frozenset(
    {
        "album_choice_near_match_mix",
        "album_choice_themes_collection",
        "album_artist_split_single",
        "album_choice_hits_bonus_disc",
        "album_choice_soundtrack_rerecording",
        # Files whose decoded audio runs longer than their header.
        "duration_mismatch_hold",
        # Resuming runs after a restart.
        "operation_runs_resume_after_restart",
        # Re-encoded and unavailable reviewed covers.
        "reviewed_cover_reencoded_pin",
        "reviewed_cover_caa_rendition_fallback",
    }
)
# 0.7.90: what a generated text cover shows, the research share of the shared provider rate
# limiters, a tagger's identity the file's names contradict, approved credits in the
# Library's spelling. v53 profiles (0.7.89) and older predate them.
V0790B_PROFILE_FIELDS = frozenset(
    {
        "representative_generated_cover_text",
        "provider_rate_research_share",
        "research_embedded_identity_conflict",
        "approved_credit_spelling",
    }
)
# 0.7.89: who owns a Various Artists album in Plex (so a compilation does not split into
# same-named albums) and which retained copy a removed duplicate's playlist entries go to. v52
# profiles (0.7.88) and older predate them.
V0789_PROFILE_FIELDS = frozenset(
    {
        "plex_various_artists_tag_authority",
        "duplicate_copies_playlist_target",
    }
)
# 0.7.88: the recovery limit proposed from the recovery volume (a fixed limit can refuse
# batches while the volume has ample free space) and the library coverage (supported files a
# scan never inventoried). v51 profiles (0.7.87) and older predate them.
V0788A_PROFILE_FIELDS = frozenset(
    {
        "recovery_limit_proposal_share_percent",
        "recovery_limit_sizing",
        "library_rescan_after_rule_change",
        "library_coverage_check_days",
    }
)
# 0.7.88: the detailed duplicate-quality model (the quality of lossy and lossless copies), its
# factors and thresholds, and the audio-quality analysis. v51 profiles (0.7.87) and older
# predate them.
V0788B_PROFILE_FIELDS = frozenset(
    {
        "duplicate_copies_quality_model",
        "duplicate_copies_quality_factors",
        "duplicate_copies_quality_bitrate_band_percent",
        "duplicate_copies_quality_vbr_preference",
        "duplicate_copies_quality_vbr_credit_percent",
        "duplicate_copies_quality_codec_equivalence",
        "duplicate_copies_transcode_sensitivity",
        "duplicate_copies_quality_clipping_per_minute",
        "duplicate_copies_quality_quiet_margin_lu",
        "duplicate_copies_quality_dr_margin_db",
        "duplicate_copies_analysis_enabled",
        "duplicate_copies_analysis_seconds",
        "duplicate_copies_analysis_workers",
        "duplicate_copies_analysis_on_preview",
        "duplicate_copies_analysis_preview_max_files",
        "duplicate_copies_analysis_skip_folders",
    }
)
# 0.7.87: oversized duplicates components split along whole albums, the Discogs sources of a
# candidate's artwork discovery and the A-side search, library.fingerprint.missing. v50
# profiles (0.7.86) and older predate them.
V0787_PROFILE_FIELDS = frozenset(
    {
        "duplicates_batch_oversized",
        "duplicates_batch_split_groups",
        "artwork_candidate_discogs_sources",
        "artwork_a_side_album_search",
        "fingerprint_skip_folders",
        "fingerprint_run_chunk_size",
        "fingerprint_run_workers",
    }
)
# 0.7.86: representative covers and covers under the preferred minimum.
# v49 profiles (0.7.85) and older predate them.
V0786_PROFILE_FIELDS = frozenset(
    {
        "reviewed_cover_below_minimum",
        "representative_cover_kinds",
        "representative_cover_generated",
        "representative_cover_license",
        "full_auto_representative_covers",
    }
)
# 0.7.85: duplicate copies per format class, Various Artists items merged after a Plex sync
# and Discogs pins checked as their reviewer downloaded them. v48 profiles (0.7.84) and older
# predate them.
V0785_PROFILE_FIELDS = frozenset(
    {
        "duplicate_copies_acoustic_match",
        "duplicate_copies_keep_per_format_class",
        "plex_various_artists_after_sync",
        "reviewed_cover_discogs_same_url",
    }
)
# 0.7.97: the settings of Plex, operations and add-ons. v60 profiles (0.7.96)
# and older predate them.
V0797B_PROFILE_FIELDS = frozenset(
    {
        "plex_regroup_verify_attempts",
        "plex_regroup_verify_delay_seconds",
        "plex_album_consolidation_mixed_groups",
        "mp2_in_mp3_container",
        "mp2_conversion_bitrate",
        "plex_agent_mismatch_detection",
        "plex_agent_mismatch_fix",
        "plex_agent_mismatch_min_files",
    }
)
# 0.7.98: the Plex agent-match review, unsupported and empty audio, damaged sources'
# containers, the Library manifest, the duplicates pass during a Plex outage, numbered titles,
# replacement copies and Plex health. v61 profiles (0.7.97) and older predate them.
V0798B_PROFILE_FIELDS = frozenset(
    {
        "plex_agent_match_reviewer_override",
        "plex_agent_match_identity_check",
        "plex_agent_match_file_ids",
        "scan_unsupported_audio",
        "zero_length_audio_report",
        "damaged_source_container",
        "library_manifest_decoded_md5",
        "library_manifest_scope",
        "duplicates_plex_outage",
        "duplicate_copies_numbered_titles",
        "replacement_copy_search",
        "plex_database_backup_check",
        "plex_database_backup_max_age_days",
        "plex_outage_alert_minutes",
        "plex_health_check_minutes",
    }
)
# 0.7.99: same-name acts, dateless album frames, the mirror fallback and health, joint-credit
# ids and the user-data audit and restore. v62 profiles (0.7.98) and older predate them.
V0799_PROFILE_FIELDS = frozenset(
    {
        "plex_agent_match_same_name_acts",
        "plex_agent_match_catalog_titles",
        "album_frames_without_date",
        "musicbrainz_mirror_fallback",
        "musicbrainz_mirror_wait_seconds",
        "musicbrainz_mirror_health_check_minutes",
        "musicbrainz_mirror_alert_minutes",
        "plex_check_joint_credit_ids",
        "joint_credit_ids_lookups",
        "duplicate_user_data_backup_cache",
        "duplicate_user_data_restore_plan",
        "duplicate_user_data_live_lookup",
        "duplicate_user_data_read_workers",
    }
)
# 0.8.0: credited names, the duplicates audit's album scope, standing refusals, receipts, the
# stale-report headline and the same-name split offer. v63 profiles (0.7.99) and older
# predate them.
V0800_PROFILE_FIELDS = frozenset(
    {
        "plex_check_credited_names",
        "duplicates_audit_album_scope",
        "duplicates_standing_refusal_members",
        "duplicates_transient_refusals",
        "duplicates_receipt_user_data",
        "duplicates_report_stale_percent",
        "plex_agent_match_split_offer",
    }
)
# 0.8.1: Plex posters, shared containers, database-backup logs, RIFF-wrapped MP3s and
# joint-credit tails. v64 profiles (0.8.0) and older predate them.
V0801_PROFILE_FIELDS = frozenset(
    {
        "plex_check_unfetchable_poster",
        "plex_check_poster_size",
        "plex_poster_upload_max_pixels",
        "plex_poster_upload_jpeg_quality",
        "plex_poster_audit_workers",
        "plex_poster_repair_cover_choice",
        "plex_poster_misidentified_check",
        "plex_regroup_shared_containers",
        "plex_database_backup_fallback",
        "plex_database_backup_log_hours",
        "riff_wrapped_mp3_repair",
        "joint_credit_non_act_tails",
        "joint_credit_single_artist_check",
    }
)
# 0.8.4: one v66 for the parts of 0.8.4. Part A: the desktop's Row height; part B: Windows
# notifications for long jobs; part C: the library statistics snapshots' retention. v65 profiles
# (0.8.1 to 0.8.3) and older predate them.
V0804A_PROFILE_FIELDS = frozenset({"table_row_height_mode"})
V0804B_PROFILE_FIELDS = frozenset({"windows_notifications"})
V0804C_PROFILE_FIELDS = frozenset({"library_statistics_retention"})
V0804_PROFILE_FIELDS = V0804A_PROFILE_FIELDS | V0804B_PROFILE_FIELDS | V0804C_PROFILE_FIELDS
# 0.8.7 (the Assistant side panel; v68): whether it is shown, its provider, its Claude model and
# its privacy level. v67 profiles (0.8.5 and 0.8.6) and older predate them.
V08XI_PROFILE_FIELDS = frozenset(
    {"assistant_enabled", "assistant_provider", "assistant_claude_model", "assistant_privacy"}
)
# 0.8.5 (the v0.8.x Review refresh): whether Review's evidence drawer is always shown. v66
# profiles (0.8.4) and older predate it.
V08XR_PROFILE_FIELDS = frozenset({"review_evidence_drawer"})
# 0.8.11 (v69): the starting profile and the Always show advanced switch.
# v68 profiles (0.8.7 to 0.8.10) and older predate them.
V08XS_PROFILE_FIELDS = frozenset({"settings_starting_profile", "settings_show_advanced"})
# 0.8.14 (v70): the Albums view's Small cover threshold and live-show detection
# (0.8.14), the cover facts' parallel reads and the scan's recording (0.8.14). v69
# profiles (0.8.11 to 0.8.13) and older predate both sets.
V08XAV_PROFILE_FIELDS = frozenset({"albums_small_cover_min_pixels", "albums_live_show_detection"})
V08XAF_PROFILE_FIELDS = frozenset({"cover_facts_read_workers", "cover_facts_at_scan"})
# 0.8.15 (v71): whether a write's stale cover facts are read again after it. v70 profiles
# (0.8.14) and older predate it.
V08XP_PROFILE_FIELDS = frozenset({"cover_facts_at_write"})
# 0.8.17 (v72): the album's main cover that Use the album's main cover writes and whether
# compilation albums are left out of Mixed covers. v71 profiles (0.8.15 and 0.8.16) and older
# predate them.
V08XK_PROFILE_FIELDS = frozenset({"mixed_covers_main_cover", "mixed_covers_compilations"})
# 0.8.19 (v73): whether a tied Mixed covers album is offered for the user's pick. v72
# profiles (0.8.17) and older predate it.
V08XL_PROFILE_FIELDS = frozenset({"mixed_covers_ties"})
# 0.8.21 (v74): the genre rules and the genre repair's sources and scope. v73
# profiles (0.8.19 and 0.8.20) and older predate them.
V08XP2_PROFILE_FIELDS = frozenset(
    {
        "junk_genres",
        "genre_spelling",
        "genre_values",
        "genre_descriptors",
        "genre_descriptor_values",
        "genre_content_labels",
        "genre_merges",
        "genre_restore_sources",
        "genre_repair_scope",
    }
)
# 0.8.x (unreleased; v75): whether a write renames a file whose path is too long to keep.
# v74 profiles (0.8.21 to 0.8.23) and older predate it.
V08XT_PROFILE_FIELDS = frozenset({"over_long_paths"})
# 0.8.25 (v76): whether a renamed file's Plex user data follows it. v75 profiles (0.8.24)
# and older predate it.
V08XRC_PROFILE_FIELDS = frozenset({"plex_rename_user_data_carry"})
# 0.8.x (unreleased; v77): the kept album's follow-up after an identity-only write and the
# renaming of files whose content is another format. v76 profiles (0.8.25 and 0.8.26) and
# older predate them.
V08XC_PROFILE_FIELDS = frozenset({"kept_release_follow_up", "content_mismatch_files"})
# 0.8.x (unreleased; v77): what Full Auto does with an MP3 whose only finding is a wrong
# duration header. v76 profiles (0.8.25 and 0.8.26) and older predate it.
V08XD_PROFILE_FIELDS = frozenset({"duration_header_handling"})
# 0.8.x (unreleased; v78): when a name's personal words count and whether an older fingerprint
# engine's failures are retried. v77 profiles (0.8.27 and 0.8.28) and older predate them.
V08XY_PROFILE_FIELDS = frozenset(
    {
        "content_personal_name_words",
        "fingerprint_retry_outdated_failures",
        "plex_merge_split_albums_after_writes",
    }
)
# 0.8.x (unreleased; v79): what hovering a Review row shows. v78 profiles (0.8.29) and older
# predate it.
V08XH_PROFILE_FIELDS = frozenset({"review_row_hover"})
# 0.8.x (unreleased; v80): how the database stores its large documents. v79 profiles (0.8.30) and
# older predate it.
V08XZ_PROFILE_FIELDS = frozenset({"database_compression"})
# 0.8.36 (part AC; v81): hard-track evidence. v80 profiles and older predate it.
V08XAC_PROFILE_FIELDS = frozenset(
    {
        "research_hard_track_threshold",
        "research_confidence_routing",
        "research_catalog_identity_evidence",
        "research_catalog_first_edition_date",
        "research_album_sequence_evidence",
        "research_live_music_archive",
        "research_backup_tags",
        "research_fingerprint_release_evidence",
        "research_lyrics_evidence",
    }
)
# 0.8.36 (part LM; v81): how a file stores several genres. v80 profiles (0.8.31 to 0.8.35) and
# older predate it.
V0836LM_PROFILE_FIELDS = frozenset({"genre_multi_value_format"})
# 0.8.36 part DQ (v81): the duplicate ranking's repairable findings, the proof a duplicate needs
# and how the re-audit's swaps are approved. v80 profiles (0.8.35) and older predate them.
V0836DQ_PROFILE_FIELDS = frozenset(
    {
        "duplicate_copies_repairable_defects",
        "duplicate_copies_repair_bitrate_steps",
        "duplicate_copies_repair_over_transcode",
        "duplicate_copies_repair_kept_copies",
        "duplicate_copies_recording_proof",
        "duplicate_copies_other_mix",
        "duplicate_reaudit_execute",
    }
)
# 0.8.37 part AC2 (v82): accuracy round 2. v81 profiles (0.8.36) and older predate it.
V0837AC2_PROFILE_FIELDS = frozenset(
    {
        "research_fingerprint_leads",
        "research_tag_match_rerun",
        "research_repeat_failure_backoff",
    }
)
# 0.8.37 (part AI; v82): the AI research report and cover image reading. v81 profiles (0.8.36)
# and older predate them.
V0837AI_PROFILE_FIELDS = frozenset(
    {
        "ai_research_report_provider",
        "ai_research_report_claude_model",
        "ai_research_report_sends",
        "ai_research_report_searches_per_track",
        "ai_research_report_track_budget_usd",
        "ai_research_report_run_budget_usd",
        "ai_research_report_monthly_budget_usd",
        "ai_cover_reading_provider",
        "ai_cover_reading_claude_model",
        "ai_cover_reading_image_budget_usd",
        "ai_cover_reading_run_budget_usd",
        "ai_cover_reading_monthly_budget_usd",
        "ai_evidence_in_research",
        "ai_evidence_tracks",
    }
)
# 0.8.37 (part LA; v82): punctuation research adds, hidden folders and the Plex scan of the
# folders moved files left. v81 profiles (0.8.36) and older predate them.
V0837LA_PROFILE_FIELDS = frozenset(
    {"research_punctuation", "hidden_folders", "plex_rescan_former_folders"}
)
# 0.8.37 (part RP; v82): the field write policies and the Full decode check's verdicts. v81
# profiles (0.8.36) and older predate them.
V0837RP_PROFILE_FIELDS = frozenset(
    {
        "field_policy_title",
        "field_policy_artist",
        "field_policy_album",
        "field_policy_date",
        "field_policy_genre",
        "field_policy_composer",
        "field_policy_producer",
        "field_policy_publisher",
        "field_policy_reviewer_values",
        "decode_verify_sensitivity",
        "decode_verify_damaged_files",
    }
)
# 0.8.37 (part QX; v82): genres an older write lost, the scheduled Library manifest check and
# the comparison with backup copies. v81 profiles (0.8.36) and older predate them.
V0837QX_PROFILE_FIELDS = frozenset(
    {
        "genre_loss_restore",
        "library_manifest_check_schedule",
        "library_manifest_check_day",
        "library_manifest_check_time",
        "library_manifest_check_missed",
        "library_manifest_check_depth",
        "backup_compare_depth",
    }
)
# 0.8.37 (part LE; v82): when Review reads its whole queue again after changes. v81 profiles
# (0.8.36) and older predate it.
V0837LE_PROFILE_FIELDS = frozenset({"review_queue_reread_seconds"})
# One v82 for the 0.8.37 parts (AC2, AI, LA, LE, QX and RP): a v81 profile names none of their
# settings.
V0837_PROFILE_FIELDS = (
    V0837AC2_PROFILE_FIELDS
    | V0837AI_PROFILE_FIELDS
    | V0837LA_PROFILE_FIELDS
    | V0837RP_PROFILE_FIELDS
    | V0837QX_PROFILE_FIELDS
    | V0837LE_PROFILE_FIELDS
)
V0838CXB_PROFILE_FIELDS = frozenset(
    {
        "research_confidence_threshold_percent",
        "scan_hidden_folders",
        "plex_check_leading_album_article",
    }
)
V0838CXC_PROFILE_FIELDS = frozenset({"review_why_pane_start"})
V0838_PROFILE_FIELDS = V0838CXA_PROFILE_FIELDS | V0838CXB_PROFILE_FIELDS | V0838CXC_PROFILE_FIELDS

V0839CXE_PROFILE_FIELDS = frozenset(
    {"intake_check_schedule", "intake_check_time", "intake_full_auto"}
)
V0839CXF_PROFILE_FIELDS = frozenset({"lossy_origin_duplicate_ranking"})
V0839_PROFILE_FIELDS = V0839CXE_PROFILE_FIELDS | V0839CXF_PROFILE_FIELDS
V0840CXH_PROFILE_FIELDS = frozenset(
    {
        "loudness_tags_enabled",
        "loudness_tags_reference_lufs",
        "loudness_tags_album",
        "loudness_tags_true_peak",
        "loudness_tags_write_mode",
    }
)
V0840CXK_PROFILE_FIELDS = frozenset(
    {"artwork_storefront_country", "artwork_preserve_capped_originals"}
)
V0840CXI_PROFILE_FIELDS = frozenset({"lyrics_lookup"})
V0840CXN_PROFILE_FIELDS = frozenset({"research_exact_edition"})
V0840CXJ_PROFILE_FIELDS = frozenset({"acoustid_contributions_enabled"})
V0840CXM_PROFILE_FIELDS = frozenset({"classical_work_tags"})
V0840_PROFILE_FIELDS = (
    V0840CXH_PROFILE_FIELDS
    | V0840CXI_PROFILE_FIELDS
    | V0840CXJ_PROFILE_FIELDS
    | V0840CXK_PROFILE_FIELDS
    | V0840CXM_PROFILE_FIELDS
    | V0840CXN_PROFILE_FIELDS
)
V0841CXQ_PROFILE_FIELDS = frozenset(
    {"lyrics_write_lrc", "artwork_save_back_cover", "artwork_save_disc_images"}
)
V0842CXY_PROFILE_FIELDS = frozenset({"full_auto_album_move_undo"})
V0843_PROFILE_FIELDS = frozenset({"copy_shared_album_images"})
V0844AW_PROFILE_FIELDS = frozenset(
    {"cover_write_skip_identical", "cover_write_keep_larger_existing"}
)
V0844CV_PROFILE_FIELDS = frozenset(
    {"conversion_location", "conversion_export_by_album", "conversion_cover_max_dimension"}
)
V0844_PROFILE_FIELDS = V0844AW_PROFILE_FIELDS | V0844CV_PROFILE_FIELDS
V0845LV_PROFILE_FIELDS = frozenset(
    {
        "audio_leveling_method",
        "audio_leveling_mode",
        "audio_leveling_target_lufs",
        "audio_leveling_missing_only",
        "audio_leveling_allow_lossy_reencode",
        "audio_leveling_physical_both",
    }
)
V0846TP_PROFILE_FIELDS = frozenset(
    {
        "field_policy_cover",
        "artwork_folder_image_format",
        "folder_art_find_album_folders_outside_audit",
    }
)
V0846DW_PROFILE_FIELDS = frozenset({"documentation_width"})
V0847GT_PROFILE_FIELDS = frozenset({"genre_hierarchy", "genre_discogs_styles"})
V0849TK_PROFILE_FIELDS = frozenset({"field_policy_bpm", "field_policy_initial_key"})
V0850PN_PROFILE_FIELDS = frozenset({"plex_music_nfo_enabled"})
V0851SS_PROFILE_FIELDS = frozenset({"startup_screen"})
V0852_TOOLS_PROFILE_FIELDS = frozenset(
    {"library_checkup", "duplicates_menu_visibility", "tools_write_pilot_first"}
)
V0852_HOME_PROFILE_FIELDS = frozenset(
    {
        "home_sections",
        "home_system_refresh_seconds",
        "home_provider_refresh_minutes",
        "home_recovery_warning_percent",
        "home_backup_warning_days",
        "home_acoustid_warning_days",
        "home_fpcalc_minimum_version",
    }
)
V0853_TAG_EDITOR_PROFILE_FIELDS = frozenset({"tag_editor_enabled", "tag_editor_batch_size"})
V0853_TAG_IMPORT_PROFILE_FIELDS = frozenset({"tag_import_blank_cells"})
V0853_DUPLICATES_PROFILE_FIELDS = frozenset(
    {
        "duplicate_copies_compare_after_scan",
        "duplicate_copies_collect_steps",
        "duplicate_copies_remember_exclusions",
        "duplicate_copies_offer_album_override",
        "duplicate_copies_pattern_pilot_groups",
        "duplicate_reaudit_confirm_review",
    }
)
V0853_PROFILE_FIELDS = (
    V0853_TAG_EDITOR_PROFILE_FIELDS
    | V0853_TAG_IMPORT_PROFILE_FIELDS
    | V0853_DUPLICATES_PROFILE_FIELDS
)
V0854_ALBUM_REVIEW_PROFILE_FIELDS = frozenset({"review_album_mode"})
V0854_PROFILE_FIELDS = V0854_ALBUM_REVIEW_PROFILE_FIELDS
V0856_CHECKUP_PROFILE_FIELDS = frozenset({"library_checkup_deep_schedule"})
V0856_PROFILE_FIELDS = V0856_CHECKUP_PROFILE_FIELDS
# 0.8.58 (v101, the release's one profile version): the monthly accuracy report's settings and
# whether numeric mood ranges in playlist rules include low-confidence scores are the portable
# fields v101 adds; Mood's review switch (MOOD_REVIEW_MACHINE_LOCAL_FIELDS) is its machine-local
# one. v100 profiles (0.8.57) and older predate all of them.
V0858_ACCURACY_PROFILE_FIELDS = frozenset(
    {
        "accuracy_report_schedule",
        "accuracy_report_day",
        "accuracy_report_time",
        "accuracy_report_window_days",
        "accuracy_report_refit_rule",
    }
)
V0858_MOOD_PLAYLIST_PROFILE_FIELDS = frozenset({"mood_playlist_include_low_confidence"})
# Whether research offers matching Discogs styles as genre proposals (off by default).
V0858_DISCOGS_GENRE_PROFILE_FIELDS = frozenset({"genre_discogs_style_proposals"})
V0858_PROFILE_FIELDS = (
    V0858_ACCURACY_PROFILE_FIELDS
    | V0858_MOOD_PLAYLIST_PROFILE_FIELDS
    | V0858_DISCOGS_GENRE_PROFILE_FIELDS
)
# 0.8.59 (v102, the release's one profile version). Each topic names the portable fields it adds
# in its own V0859_*_PROFILE_FIELDS set and V0859_PROFILE_FIELDS joins them (one argument per
# topic); tests strip the whole set when they simulate a v101 or older profile. A v101 profile
# (0.8.58) and older predate all of them: it imports without them and the receiving computer
# keeps its own values. Display preferences stay in _LOCAL_DISPLAY_FIELDS, never here.
# Library container folders: the folder names that hold part of a library and never name an
# artist or an album (part evidence-naming).
V0859_EVIDENCE_NAMING_PROFILE_FIELDS = frozenset({"library_container_folders"})
# Whether the re-audit of past duplicate removals uses a proven backup copy from the mirror
# folders when managed recovery no longer has the removed file (part reaudit-mirrors).
V0859_REAUDIT_MIRRORS_PROFILE_FIELDS = frozenset({"duplicate_reaudit_use_backup_copies"})
# The accuracy report's and the refit's minimum samples and how many of an album's tracks must
# agree before quick approval (part T0945, review thresholds). Its approval-pace settings are
# display preferences (V0859_REVIEW_PACE_LOCAL_DISPLAY_FIELDS).
V0859_THRESHOLD_PROFILE_FIELDS = frozenset(
    {
        "accuracy_report_min_decisions",
        "confidence_refit_min_examples",
        "review_album_agreement",
    }
)
# The custom tag fields the tag editor offers (part T0934, custom tags).
V0859_CUSTOM_TAG_PROFILE_FIELDS = frozenset({"tag_editor_custom_fields"})
# Whether tags taken from file and folder names may replace values a file already has (part
# T0935, tags from names).
V0859_TAG_NAMES_PROFILE_FIELDS = frozenset({"tag_names_allow_overwrite"})
V0859_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0859_EVIDENCE_NAMING_PROFILE_FIELDS,
    V0859_REAUDIT_MIRRORS_PROFILE_FIELDS,
    V0859_THRESHOLD_PROFILE_FIELDS,
    V0859_CUSTOM_TAG_PROFILE_FIELDS,
    V0859_TAG_NAMES_PROFILE_FIELDS,
)
# 0.8.60 (v103, the release's one profile version). Each topic names the portable fields it adds
# in its own V0860_*_PROFILE_FIELDS set and V0860_PROFILE_FIELDS joins them (one argument per
# topic); tests strip the whole set when they simulate a v102 or older profile. A v102 profile
# (0.8.59) and older predate all of them: it imports without them and the receiving computer
# keeps its own values. Display preferences stay in _LOCAL_DISPLAY_FIELDS, never here.
# 0.8.60 (T0925): Library's recent-changes window and whether it lists outside changes.
V0860_LIBRARY_PROFILE_FIELDS = frozenset(
    {"library_recent_changes_days", "library_recent_changes_include_outside"}
)
# 0.8.60 (T0952): whether local playlist files follow confirmed file changes.
V0860_PLAYLIST_FILES_PROFILE_FIELDS = frozenset({"playlist_files_follow_changes"})
# 0.8.60 (T0948): which repeat of a track a Plex playlist keeps, and whether removing repeats
# may write to Plex (off by default).
V0860_PLEX_PLAYLIST_REPEAT_PROFILE_FIELDS = frozenset(
    {"plex_playlist_repeat_keep", "plex_playlist_repeat_write_enabled"}
)
# 0.8.60 (T0911): whether Review looks up linked Wikidata release evidence.
V0860_WIKIDATA_RELEASE_PROFILE_FIELDS = frozenset({"wikidata_release_corroboration_enabled"})
# 0.8.60 (T0947): whether artwork offers show posters for live recordings.
V0860_SHOW_POSTER_PROFILE_FIELDS = frozenset({"artwork_show_posters_enabled"})
V0860_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0860_LIBRARY_PROFILE_FIELDS,
    V0860_PLAYLIST_FILES_PROFILE_FIELDS,
    V0860_PLEX_PLAYLIST_REPEAT_PROFILE_FIELDS,
    V0860_WIKIDATA_RELEASE_PROFILE_FIELDS,
    V0860_SHOW_POSTER_PROFILE_FIELDS,
)
# 0.8.61 (v104, the release's one profile version). Each topic names the portable fields it adds
# in its own V0861_*_PROFILE_FIELDS set and V0861_PROFILE_FIELDS joins them (one argument per
# topic); tests strip the whole set when they simulate a v103 or older profile. A v103 profile
# (0.8.60) and older predate all of them: it imports without them and the receiving computer
# keeps its own values. Display preferences stay in _LOCAL_DISPLAY_FIELDS, never here.
# 0.8.61 (T0959): the Missing albums report's release types, official releases only and title
# match.
V0861_MISSING_ALBUMS_PROFILE_FIELDS = frozenset(
    {"missing_albums_types", "missing_albums_official_only", "missing_albums_title_match"}
)
# 0.8.61 (T0950): what the lossless gain method does to AAC files.
V0861_AAC_GAIN_PROFILE_FIELDS = frozenset({"audio_leveling_aac_gain"})
# 0.8.61 (T0961): whether a WAV tag write also writes the RIFF INFO list and in which text, and
# whether Full Auto and processing convert WAV files or tag them in place.
V0861_FORMAT_TAGS_PROFILE_FIELDS = frozenset(
    {"wav_riff_info_tags", "wav_riff_info_text", "wav_processing"}
)
# 0.8.61 (T0958): how old a MusicBrainz match must be before Check matched tracks against
# MusicBrainz compares it again.
V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS = frozenset({"musicbrainz_recheck_age"})
# 0.8.61 (Back and Forward): what Back and Forward step through.
V0861_BACK_FORWARD_PROFILE_FIELDS = frozenset({"navigation_history_scope"})
# 0.8.61 (Analytics filters): what a plain click on an Analytics chart's mark does.
V0861_ANALYTICS_FILTERS_PROFILE_FIELDS = frozenset({"analytics_chart_click"})
# 0.8.61 (video duplicates): whether files with a video track
# take part in Duplicates.
V0861_VIDEO_DUPLICATES_PROFILE_FIELDS = frozenset({"duplicate_copies_video_tracks"})
# 0.8.61 (repair on Apply): what Apply does with an approved file whose integrity audit found
# damage.
V0861_REPAIR_ON_APPLY_PROFILE_FIELDS = frozenset({"approved_damage_handling"})
V0861_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0861_MISSING_ALBUMS_PROFILE_FIELDS,
    V0861_AAC_GAIN_PROFILE_FIELDS,
    V0861_FORMAT_TAGS_PROFILE_FIELDS,
    V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS,
    V0861_BACK_FORWARD_PROFILE_FIELDS,
    V0861_ANALYTICS_FILTERS_PROFILE_FIELDS,
    V0861_VIDEO_DUPLICATES_PROFILE_FIELDS,
    V0861_REPAIR_ON_APPLY_PROFILE_FIELDS,
    V0861_STUCK_APPLY_PROFILE_FIELDS,
    V0861_PLAYLIST_INDEX_PROFILE_FIELDS,
)
# 0.8.62 (v105, the release's one profile version). Each topic names the portable fields it adds
# in its own V0862_*_PROFILE_FIELDS set and V0862_PROFILE_FIELDS joins them (one argument per
# topic); tests strip the whole set when they simulate a v104 or older profile, which predates
# all of them. Machine-local settings and display preferences never go here.
# 0.8.62 (job controls): what closing the window does to a server job it started or continued.
V0862_JOB_CONTROLS_PROFILE_FIELDS = frozenset({"server_job_on_window_close"})
# 0.8.62 (plugins that propose): the proposal limits per run and per day, whether a removed
# plugin's waiting proposals are withdrawn, and whether plugin evidence joins Deep Research.
V0862_PLUGINS_PROFILE_FIELDS = frozenset(
    {
        "plugin_proposals_per_run",
        "plugin_proposals_per_day",
        "plugin_removal_proposals",
        "plugin_evidence_in_deep_research",
    }
)
# 0.8.62 (Matroska and WebM): whether a Matroska or WebM write also writes the names
# FFmpeg-based players read for the album, and whether audio-only .webm and .mkv files are
# proposed the .mka name media servers import.
V0862_MATROSKA_TAGS_PROFILE_FIELDS = frozenset({"matroska_ffmpeg_names"})
V0862_MKA_RENAME_PROFILE_FIELDS = frozenset({"matroska_rename_to_mka"})
V0862_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0862_BROWSER_REVIEW_PROFILE_FIELDS,
    V0862_JOB_CONTROLS_PROFILE_FIELDS,
    V0862_PLUGINS_PROFILE_FIELDS,
    V0862_MATROSKA_TAGS_PROFILE_FIELDS,
    V0862_MKA_RENAME_PROFILE_FIELDS,
)
# 0.8.63 (v106, the release's one profile version). Each topic names the portable fields it adds
# in its own V0863_*_PROFILE_FIELDS set and V0863_PROFILE_FIELDS joins them (one argument per
# topic); tests strip the whole set when they simulate a v105 or older profile, which predates
# all of them. Machine-local settings and display preferences never go here.
# 0.8.63 (the Genre explorer): how its charts count: the year, tracks with several genres,
# genres outside the families, artist names and plays from several programs.
V0863_GENRES_PROFILE_FIELDS = frozenset(
    {
        "genres_over_time_year",
        "genres_over_time_counting",
        "genres_over_time_other",
        "genres_over_time_artist_names",
        "genres_over_time_plays",
    }
)
# 0.8.63: whether Review's Apply converts an approved MPEG
# Layer II file under an .mp3 name first, or leaves it out naming the conversion.
V0863_LAYER_II_APPLY_PROFILE_FIELDS = frozenset({"approved_layer_ii_handling"})
V0863_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0863_MEDIA_SERVERS_PROFILE_FIELDS,
    V0863_GENRES_PROFILE_FIELDS,
    V0863_LAYER_II_APPLY_PROFILE_FIELDS,
)
# 0.8.64 (v107, the release's one profile version). Each topic names the portable fields it adds
# in its own V0864_*_PROFILE_FIELDS set and V0864_PROFILE_FIELDS joins them (one argument per
# topic); tests strip the whole set when they simulate a v106 or older profile, which predates
# all of them. Machine-local settings and display preferences never go here.
# 0.8.64: measure mood, tempo and key overnight: whether, the
# nightly window and what is measured.
V0864_OVERNIGHT_MEASURE_PROFILE_FIELDS = frozenset(
    {
        "overnight_measure",
        "overnight_measure_start",
        "overnight_measure_end",
        "overnight_measure_tempo_key",
        "overnight_measure_mood",
    }
)
# 0.8.64: when the playlist index checks the whole library.
V0864_PLAYLIST_CHECK_PROFILE_FIELDS = frozenset({"playlist_index_check_mode"})
# 0.8.64: how often Plex's whole play history is read again
# on its own, so a play deleted in Plex stops counting.
V0864_PLEX_PLAYS_PROFILE_FIELDS = frozenset({"plex_plays_read_all_again"})
V0864_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0864_OVERNIGHT_MEASURE_PROFILE_FIELDS,
    V0864_PLAYLIST_CHECK_PROFILE_FIELDS,
    V0864_JRIVER_PROFILE_FIELDS,
    V0864_PLEX_PLAYS_PROFILE_FIELDS,
)
# Profiles from 0.8.64 predate the overnight Plex follow-up choice.
V0865_PLEX_FOLLOWUP_PROFILE_FIELDS = frozenset({"plex_nightly_followup"})
# 0.9.1 (v109, the release's one profile version). Each topic names the portable fields it adds
# in its own V0910_*_PROFILE_FIELDS set and V0910_PROFILE_FIELDS joins them (one argument per
# topic); tests strip the whole set when they simulate a v108 or older profile, which predates
# all of them. Machine-local settings and display preferences never go here.
# 0.9.1: what Trim song starts and ends looks for.
V0910_AUDIO_TRIM_PROFILE_FIELDS = frozenset(
    {"audio_trim_silence_seconds", "audio_trim_keep_seconds", "audio_trim_silence_level_db"}
)
V0910_PROFILE_FIELDS: frozenset[str] = frozenset().union(V0910_AUDIO_TRIM_PROFILE_FIELDS)
# 0.9.2 (v110, the release's one profile version), built like 0.9.1's: a topic with new portable
# fields adds its own V0920_*_PROFILE_FIELDS set here. The path template adds none: it may hold
# new parts, such as the year, which 0.9.1 cannot read, so 0.9.1 must refuse the whole profile.
# 0.9.2: what happens to the other files of an album's folder.
V0920_NAMING_PROFILE_FIELDS = frozenset({"move_folder_rest"})
V0920_PROFILE_FIELDS: frozenset[str] = frozenset().union(V0920_NAMING_PROFILE_FIELDS)
V0940_LYRICS_PROFILE_FIELDS = frozenset({"local_lyrics_enabled"})
V0940_LETTERS_PROFILE_FIELDS = frozenset({"review_garbled_letters"})
V0940_DISC_TITLE_PROFILE_FIELDS = frozenset({"fill_missing_disc_titles"})
V0940_SORT_NAMES_PROFILE_FIELDS = frozenset({"fill_missing_sort_names"})
V0940_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0940_DISC_TITLE_PROFILE_FIELDS,
    V0940_SORT_NAMES_PROFILE_FIELDS,
    V0940_LETTERS_PROFILE_FIELDS,
    V0940_LYRICS_PROFILE_FIELDS,
)
V0950_SONG_ARTISTS_PROFILE_FIELDS = frozenset({"fill_missing_song_artists"})
V0950_PROFILE_FIELDS: frozenset[str] = frozenset().union(V0950_SONG_ARTISTS_PROFILE_FIELDS)
V0960_CONDUCTOR_PROFILE_FIELDS = frozenset({"fill_missing_conductor"})
V0960_PROFILE_FIELDS: frozenset[str] = frozenset().union(V0960_CONDUCTOR_PROFILE_FIELDS)
# 0.9.8, v114: orchestra and soloist credits.
V0980_CLASSICAL_CREDITS_PROFILE_FIELDS = frozenset(
    {"fill_missing_orchestra", "fill_missing_soloists"}
)
# 0.9.8, v115: artist names in your own alphabet.
V0980_ALPHABET_PROFILE_FIELDS = frozenset(
    {
        "artist_names_alphabet",
        "artist_names_alphabet_languages",
        "artist_names_alphabet_scripts",
    }
)
# Every field 0.9.8 adds (v114 and v115).
V0980_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0980_CLASSICAL_CREDITS_PROFILE_FIELDS, V0980_ALPHABET_PROFILE_FIELDS
)
# 0.9.9, v116: the change to ID3v2.4 with a separate artist list.
V0990_ID3V24_PROFILE_FIELDS = frozenset({"song_artists_id3v24"})
V0990_PROFILE_FIELDS: frozenset[str] = frozenset().union(V0990_ID3V24_PROFILE_FIELDS)
# 0.9.10, v117: whether to ask Deezer and when to play an alert.
V09100_PROFILE_FIELDS: frozenset[str] = frozenset({"deezer_enabled", "notification_sounds"})
# 0.9.11 (v118, the release's one profile version): a topic with new portable fields adds its own
# V0911_*_PROFILE_FIELDS set here. The Sound workshop: bits of a lossless file made from a lossy
# song, and what Duplicates does with the workshop's copies.
V0911_SOUND_PROFILE_FIELDS = frozenset(
    {"duplicate_copies_sound_workshop", "sound_lossy_source_bits"}
)
V0911_RECOVERY_PROFILE_FIELDS = frozenset({"full_auto_recovery_response"})
V0911_WRITE_PROFILE_FIELDS = frozenset({"write_confirmation_policy"})
V0911_LIMITS_PROFILE_FIELDS = frozenset({"diagnostics_file_kib"})
V0911_COVER_PROFILE_FIELDS = frozenset(
    {"artwork_scope", "artwork_selection", "artwork_replacement"}
)
V0911_REVIEW_PROFILE_FIELDS = frozenset({"full_auto_reviewed_metadata"})
V0911_BATCH_PROFILE_FIELDS = frozenset({"batch_failure_limit"})
V0911_EXTERNAL_EDIT_PROFILE_FIELDS = frozenset({"external_edit_response"})
# 0.9.13 (v119): the form of the main menu travels with a profile.
V0913_MENU_PROFILE_FIELDS = frozenset({"main_menu_form"})
# 0.9.11: what a tool starts with when a person opens it. 0.9.12 added the hidden songs under the
# same schema number, so a v118 file may lack them.
V0912_TOOL_PROFILE_FIELDS = frozenset({"tool_check_hidden_songs"})
V0911_TOOL_PROFILE_FIELDS = (
    frozenset(
        {
            "tool_check_duration_header",
            "tool_check_final_frames",
            "tool_check_flac_rebuild",
            "tool_check_mp4_container",
            "tool_deep_after",
            "tool_folder_depth",
            "tool_playlist_order",
            "tool_sync_compare",
            "tool_trim_seconds",
        }
    )
    | V0912_TOOL_PROFILE_FIELDS
)
V0911_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0911_TOOL_PROFILE_FIELDS,
    {"notification_sounds"},
    V0911_SOUND_PROFILE_FIELDS,
    V0911_LIMITS_PROFILE_FIELDS,
    V0911_COVER_PROFILE_FIELDS,
    V0911_RECOVERY_PROFILE_FIELDS,
    V0911_REVIEW_PROFILE_FIELDS,
    V0911_WRITE_PROFILE_FIELDS,
    V0911_BATCH_PROFILE_FIELDS,
    V0911_EXTERNAL_EDIT_PROFILE_FIELDS,
)
V0913_INBOX_PROFILE_FIELDS = frozenset(
    [
        "intake_run_songs",
        "intake_daily_limit",
        "intake_settle_minutes",
        "intake_source_retry_days",
        "intake_playlist_wait_hours",
        "intake_remove_empty",
        "intake_pause_full_screen",
    ]
)
V0913_PROFILE_FIELDS: frozenset[str] = frozenset().union(
    V0913_MENU_PROFILE_FIELDS, V0913_INBOX_PROFILE_FIELDS
)
# Profiles from 0.9.11 and 0.9.12 leave the local menu and Inbox choices alone.
_V118_PORTABLE_FIELDS = tuple(
    field for field in _PORTABLE_FIELDS if field not in V0913_PROFILE_FIELDS
)
# The fields a v117 profile (0.9.10) holds: every v118 field but 0.9.11's.
_V117_PORTABLE_FIELDS = tuple(
    field for field in _V118_PORTABLE_FIELDS if field not in V0911_PROFILE_FIELDS
)
# The fields a v116 profile (0.9.9) holds: every v117 field but 0.9.10's.
_V116_PORTABLE_FIELDS = tuple(
    field for field in _V117_PORTABLE_FIELDS if field not in V09100_PROFILE_FIELDS
)
# The fields a v115 profile (0.9.8) holds: every v116 field but 0.9.9's.
_V115_PORTABLE_FIELDS = tuple(
    field for field in _V116_PORTABLE_FIELDS if field not in V0990_PROFILE_FIELDS
)
# The fields a v114 profile holds: every v115 field but the alphabet ones.
_V114_PORTABLE_FIELDS = tuple(
    field for field in _V115_PORTABLE_FIELDS if field not in V0980_ALPHABET_PROFILE_FIELDS
)
# The fields a v113 profile (0.9.6 and 0.9.7) holds: every v114 field but the credits.
_V113_PORTABLE_FIELDS = tuple(
    field for field in _V114_PORTABLE_FIELDS if field not in V0980_CLASSICAL_CREDITS_PROFILE_FIELDS
)
# The fields a v112 profile (0.9.5) holds: every v113 field but 0.9.6's.
_V112_PORTABLE_FIELDS = tuple(
    field for field in _V113_PORTABLE_FIELDS if field not in V0960_PROFILE_FIELDS
)
# The fields a v111 profile (0.9.4) holds: every v112 field but 0.9.5's.
_V111_PORTABLE_FIELDS = tuple(
    field for field in _V112_PORTABLE_FIELDS if field not in V0950_PROFILE_FIELDS
)
# The fields a v110 profile (0.9.2) holds: every v111 field but 0.9.4's.
_V110_PORTABLE_FIELDS = tuple(
    field for field in _V111_PORTABLE_FIELDS if field not in V0940_PROFILE_FIELDS
)
# The fields a v109 profile (0.9.1) holds: every v110 field but 0.9.2's.
_V109_PORTABLE_FIELDS = tuple(
    field for field in _V110_PORTABLE_FIELDS if field not in V0920_PROFILE_FIELDS
)
# The fields a v108 profile (0.9.0) holds: every v109 field but 0.9.1's.
_V108_PORTABLE_FIELDS = tuple(
    field for field in _V109_PORTABLE_FIELDS if field not in V0910_PROFILE_FIELDS
)
_V107_PORTABLE_FIELDS = tuple(
    field for field in _V108_PORTABLE_FIELDS if field not in V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
)
# The fields a v106 profile (0.8.63) holds: every v107 field but 0.8.64's.
_V106_PORTABLE_FIELDS = tuple(
    field for field in _V107_PORTABLE_FIELDS if field not in V0864_PROFILE_FIELDS
)
# The fields a v105 profile (0.8.62) holds: every v106 field but 0.8.63's.
_V105_PORTABLE_FIELDS = tuple(
    field for field in _V106_PORTABLE_FIELDS if field not in V0863_PROFILE_FIELDS
)
# The fields a v104 profile (0.8.61) holds: every v105 field but 0.8.62's.
_V104_PORTABLE_FIELDS = tuple(
    field for field in _V105_PORTABLE_FIELDS if field not in V0862_PROFILE_FIELDS
)
_V103_PORTABLE_FIELDS = tuple(
    field for field in _V104_PORTABLE_FIELDS if field not in V0861_PROFILE_FIELDS
)
_V102_PORTABLE_FIELDS = tuple(
    field for field in _V103_PORTABLE_FIELDS if field not in V0860_PROFILE_FIELDS
)
_V101_PORTABLE_FIELDS = tuple(
    field for field in _V102_PORTABLE_FIELDS if field not in V0859_PROFILE_FIELDS
)
_V100_PORTABLE_FIELDS = tuple(
    field for field in _V101_PORTABLE_FIELDS if field not in V0858_PROFILE_FIELDS
)
_V99_PORTABLE_FIELDS = tuple(
    field for field in _V100_PORTABLE_FIELDS if field not in V0856_PROFILE_FIELDS
)
_V98_PORTABLE_FIELDS = tuple(
    field for field in _V99_PORTABLE_FIELDS if field not in V0854_PROFILE_FIELDS
)
_V97_PORTABLE_FIELDS = tuple(
    field for field in _V98_PORTABLE_FIELDS if field not in V0853_PROFILE_FIELDS
)
_V96_PORTABLE_FIELDS = tuple(
    field
    for field in _V97_PORTABLE_FIELDS
    if field not in V0852_HOME_PROFILE_FIELDS | V0852_TOOLS_PROFILE_FIELDS
)
_V95_PORTABLE_FIELDS = tuple(
    field for field in _V96_PORTABLE_FIELDS if field not in V0851SS_PROFILE_FIELDS
)
_V94_PORTABLE_FIELDS = tuple(
    field for field in _V95_PORTABLE_FIELDS if field not in V0850PN_PROFILE_FIELDS
)
_V93_PORTABLE_FIELDS = tuple(
    field for field in _V94_PORTABLE_FIELDS if field not in V0849TK_PROFILE_FIELDS
)
_V91_PORTABLE_FIELDS = tuple(
    field for field in _V93_PORTABLE_FIELDS if field not in V0847GT_PROFILE_FIELDS
)
_V90_PORTABLE_FIELDS = tuple(
    field
    for field in _V91_PORTABLE_FIELDS
    if field not in V0846TP_PROFILE_FIELDS | V0846DW_PROFILE_FIELDS
)
_V89_PORTABLE_FIELDS = tuple(
    field for field in _V90_PORTABLE_FIELDS if field not in V0845LV_PROFILE_FIELDS
)
_V88_PORTABLE_FIELDS = tuple(
    field for field in _V89_PORTABLE_FIELDS if field not in V0844_PROFILE_FIELDS
)
_V87_PORTABLE_FIELDS = tuple(
    field for field in _V88_PORTABLE_FIELDS if field not in V0843_PROFILE_FIELDS
)
_V86_PORTABLE_FIELDS = tuple(
    field for field in _V87_PORTABLE_FIELDS if field not in V0842CXY_PROFILE_FIELDS
)
_V85_PORTABLE_FIELDS = tuple(
    field for field in _V86_PORTABLE_FIELDS if field not in V0841CXQ_PROFILE_FIELDS
)
_V84_PORTABLE_FIELDS = tuple(
    field for field in _V85_PORTABLE_FIELDS if field not in V0840_PROFILE_FIELDS
)
_V83_PORTABLE_FIELDS = tuple(
    field for field in _V84_PORTABLE_FIELDS if field not in V0839_PROFILE_FIELDS
)

_V82_PORTABLE_FIELDS = tuple(
    field
    for field in UserSettings.model_fields
    if field not in (_PRE_V83_MACHINE_LOCAL_FIELDS | V0838CXA_MACHINE_LOCAL_FIELDS)
    and field not in V0838_PROFILE_FIELDS
    and field not in V0839_PROFILE_FIELDS | V0839_MACHINE_LOCAL_FIELDS
    and field not in V0913_INBOX_MACHINE_LOCAL_FIELDS
    and field not in V0840_PROFILE_FIELDS | V0840CXI_MACHINE_LOCAL_FIELDS | V0841CXQ_PROFILE_FIELDS
    and field not in V0840CXN_MACHINE_LOCAL_FIELDS | V0842CXY_PROFILE_FIELDS | V0843_PROFILE_FIELDS
    and field not in V0844_PROFILE_FIELDS | V0844CV_MACHINE_LOCAL_FIELDS | V0845LV_PROFILE_FIELDS
    and field not in V0846TP_PROFILE_FIELDS | V0846DW_PROFILE_FIELDS | V0847GT_PROFILE_FIELDS
    and field not in V0848MS_MACHINE_LOCAL_FIELDS | V0849TK_PROFILE_FIELDS | V0850PN_PROFILE_FIELDS
    and field not in V0851SS_PROFILE_FIELDS | MOOD_MACHINE_LOCAL_FIELDS
    and field not in LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
    and field not in V0852_HOME_PROFILE_FIELDS | V0852_TOOLS_PROFILE_FIELDS
    and field not in V0853_PROFILE_FIELDS
    and field not in V0854_PROFILE_FIELDS
    and field not in V0854_MACHINE_LOCAL_FIELDS | _LOCAL_DISPLAY_FIELDS
    and field not in V0860_RECOGNITION_MACHINE_LOCAL_FIELDS
    and field not in V0856_PROFILE_FIELDS
    and field not in V0858_PROFILE_FIELDS
    and field not in V0859_PROFILE_FIELDS
    and field not in V0860_INSTALLER_MACHINE_LOCAL_FIELDS
    and field not in V0860_PROFILE_FIELDS
    and field not in V0860_LASTFM_MACHINE_LOCAL_FIELDS
    and field not in V0861_PROFILE_FIELDS
    and field not in V0862_PROFILE_FIELDS
    and field not in V0862_MACHINE_LOCAL_FIELDS
    and field not in V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS
    and field not in V0863_PROFILE_FIELDS
    and field not in V0864_PLEX_PLAYS_MACHINE_LOCAL_FIELDS
    and field not in V0864_PROFILE_FIELDS
    and field not in V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
    and field not in V0910_PROFILE_FIELDS
    and field not in V0920_PROFILE_FIELDS
    and field not in V0940_PROFILE_FIELDS
    and field not in V0950_PROFILE_FIELDS
    and field not in V0960_PROFILE_FIELDS
    and field not in V0980_PROFILE_FIELDS
    and field not in V0990_PROFILE_FIELDS
    and field not in V09100_PROFILE_FIELDS
    and field not in V0913_PROFILE_FIELDS
    and field not in V0911_PROFILE_FIELDS
    and field not in V0911_SOUND_MACHINE_LOCAL_FIELDS
    and field not in V0911_FOLDER_TRUST_MACHINE_LOCAL_FIELDS
    and field not in V0911_BUDGET_MACHINE_LOCAL_FIELDS
    and field not in V0911_RECOVERY_MACHINE_LOCAL_FIELDS
    and field not in V0869_SERVER_HISTORY_MACHINE_LOCAL_FIELDS
    and field not in V0910_CUE_MACHINE_LOCAL_FIELDS
)

_V81_PORTABLE_FIELDS = tuple(
    field for field in _V82_PORTABLE_FIELDS if field not in V0837_PROFILE_FIELDS
)
# One v81 for parts AC, LM and DQ: a v80 profile names none of their settings.
_V80_PORTABLE_FIELDS = tuple(
    field
    for field in _V81_PORTABLE_FIELDS
    if field not in V08XAC_PROFILE_FIELDS
    and field not in V0836LM_PROFILE_FIELDS
    and field not in V0836DQ_PROFILE_FIELDS
)
_V79_PORTABLE_FIELDS = tuple(
    field for field in _V80_PORTABLE_FIELDS if field not in V08XZ_PROFILE_FIELDS
)
_V78_PORTABLE_FIELDS = tuple(
    field for field in _V79_PORTABLE_FIELDS if field not in V08XH_PROFILE_FIELDS
)
_V77_PORTABLE_FIELDS = tuple(
    field for field in _V78_PORTABLE_FIELDS if field not in V08XY_PROFILE_FIELDS
)
# One v77 for both sets: a v76 profile names neither set's settings.
_V76_PORTABLE_FIELDS = tuple(
    field
    for field in _V77_PORTABLE_FIELDS
    if field not in V08XC_PROFILE_FIELDS and field not in V08XD_PROFILE_FIELDS
)
_V75_PORTABLE_FIELDS = tuple(
    field for field in _V76_PORTABLE_FIELDS if field not in V08XRC_PROFILE_FIELDS
)
# 0.8.x (unreleased, v75): a fingerprint-confirmed edit's parent album and the MusicBrainz
# mirror's busy retries and browse time limit. v74 profiles (0.8.21 to 0.8.23) and older predate
# them.
V08XF_PROFILE_FIELDS = frozenset(
    {
        "album_choice_fingerprint_edit",
        "musicbrainz_mirror_busy_retries",
        "musicbrainz_browse_time_limit_seconds",
    }
)
# One v75 for both sets: a v74 profile names neither set's settings.
_V74_PORTABLE_FIELDS = tuple(
    field
    for field in _V75_PORTABLE_FIELDS
    if field not in V08XT_PROFILE_FIELDS and field not in V08XF_PROFILE_FIELDS
)
_V73_PORTABLE_FIELDS = tuple(
    field for field in _V74_PORTABLE_FIELDS if field not in V08XP2_PROFILE_FIELDS
)
_V72_PORTABLE_FIELDS = tuple(
    field for field in _V73_PORTABLE_FIELDS if field not in V08XL_PROFILE_FIELDS
)
_V71_PORTABLE_FIELDS = tuple(
    field for field in _V72_PORTABLE_FIELDS if field not in V08XK_PROFILE_FIELDS
)
_V70_PORTABLE_FIELDS = tuple(
    field for field in _V71_PORTABLE_FIELDS if field not in V08XP_PROFILE_FIELDS
)
_V69_PORTABLE_FIELDS = tuple(
    field
    for field in _V70_PORTABLE_FIELDS
    if field not in V08XAV_PROFILE_FIELDS | V08XAF_PROFILE_FIELDS
)
_V68_PORTABLE_FIELDS = tuple(
    field for field in _V69_PORTABLE_FIELDS if field not in V08XS_PROFILE_FIELDS
)
_V67_PORTABLE_FIELDS = tuple(
    field for field in _V68_PORTABLE_FIELDS if field not in V08XI_PROFILE_FIELDS
)
_V66_PORTABLE_FIELDS = tuple(
    field for field in _V67_PORTABLE_FIELDS if field not in V08XR_PROFILE_FIELDS
)
_V65_PORTABLE_FIELDS = tuple(
    field for field in _V66_PORTABLE_FIELDS if field not in V0804_PROFILE_FIELDS
)
_V64_PORTABLE_FIELDS = tuple(
    field for field in _V65_PORTABLE_FIELDS if field not in V0801_PROFILE_FIELDS
)
_V63_PORTABLE_FIELDS = tuple(
    field for field in _V64_PORTABLE_FIELDS if field not in V0800_PROFILE_FIELDS
)
_V62_PORTABLE_FIELDS = tuple(
    field for field in _V63_PORTABLE_FIELDS if field not in V0799_PROFILE_FIELDS
)
# One v62 for both sets of 0.7.98: a v61 profile (0.7.97) names neither set's settings.
_V61_PORTABLE_FIELDS = tuple(
    field
    for field in _V62_PORTABLE_FIELDS
    if field not in V0798A_PROFILE_FIELDS and field not in V0798B_PROFILE_FIELDS
)
# One v61 for both sets of 0.7.97: a v60 profile names neither set's settings.
_V60_PORTABLE_FIELDS = tuple(
    field
    for field in _V61_PORTABLE_FIELDS
    if field not in V0797A_PROFILE_FIELDS and field not in V0797B_PROFILE_FIELDS
)
_V59_PORTABLE_FIELDS = tuple(
    field
    for field in _V60_PORTABLE_FIELDS
    if field not in V0796A_PROFILE_FIELDS
    and field not in V0796B_PROFILE_FIELDS
    and field not in V0796C_PROFILE_FIELDS
)
_V58_PORTABLE_FIELDS = tuple(
    field for field in _V59_PORTABLE_FIELDS if field not in V0795_PROFILE_FIELDS
)
_V57_PORTABLE_FIELDS = tuple(
    field
    for field in _V58_PORTABLE_FIELDS
    if field not in V0794A_PROFILE_FIELDS and field not in V0794B_PROFILE_FIELDS
)
_V56_PORTABLE_FIELDS = tuple(
    field for field in _V57_PORTABLE_FIELDS if field not in V0793_PROFILE_FIELDS
)
_V55_PORTABLE_FIELDS = tuple(
    field for field in _V56_PORTABLE_FIELDS if field not in V0792_PROFILE_FIELDS
)
_V54_PORTABLE_FIELDS = tuple(
    field for field in _V55_PORTABLE_FIELDS if field not in V0791_PROFILE_FIELDS
)
_V53_PORTABLE_FIELDS = tuple(
    field
    for field in _V54_PORTABLE_FIELDS
    if field not in V0790A_PROFILE_FIELDS and field not in V0790B_PROFILE_FIELDS
)
_V52_PORTABLE_FIELDS = tuple(
    field for field in _V53_PORTABLE_FIELDS if field not in V0789_PROFILE_FIELDS
)
_V51_PORTABLE_FIELDS = tuple(
    field
    for field in _V52_PORTABLE_FIELDS
    if field not in V0788A_PROFILE_FIELDS and field not in V0788B_PROFILE_FIELDS
)
_V50_PORTABLE_FIELDS = tuple(
    field for field in _V51_PORTABLE_FIELDS if field not in V0787_PROFILE_FIELDS
)
_V49_PORTABLE_FIELDS = tuple(
    field for field in _V50_PORTABLE_FIELDS if field not in V0786_PROFILE_FIELDS
)
_V48_PORTABLE_FIELDS = tuple(
    field for field in _V49_PORTABLE_FIELDS if field not in V0785_PROFILE_FIELDS
)
_V47_PORTABLE_FIELDS = tuple(
    field for field in _V48_PORTABLE_FIELDS if field not in V0784_PROFILE_FIELDS
)
_V46_PORTABLE_FIELDS = tuple(
    field for field in _V47_PORTABLE_FIELDS if field not in V0783_PROFILE_FIELDS
)
_V45_PORTABLE_FIELDS = tuple(
    field for field in _V46_PORTABLE_FIELDS if field not in V0782B_PROFILE_FIELDS
)
_V44_PORTABLE_FIELDS = tuple(
    field for field in _V45_PORTABLE_FIELDS if field not in V0782A_PROFILE_FIELDS
)
_V43_PORTABLE_FIELDS = tuple(
    field for field in _V44_PORTABLE_FIELDS if field not in V0779B_PROFILE_FIELDS
)
_V41_PORTABLE_FIELDS = tuple(
    field for field in _V43_PORTABLE_FIELDS if field not in V0779A_PROFILE_FIELDS
)
_V40_PORTABLE_FIELDS = tuple(
    field for field in _V41_PORTABLE_FIELDS if field not in V0778A_PROFILE_FIELDS
)
_V39_PORTABLE_FIELDS = tuple(
    field for field in _V40_PORTABLE_FIELDS if field not in V0777_PROFILE_FIELDS
)
_V38_PORTABLE_FIELDS = tuple(
    field for field in _V39_PORTABLE_FIELDS if field not in V0773_PROFILE_FIELDS
)
# 0.7.72: whether an album change that keeps its previous album's cover because of the
# store-graphic setting is flagged. v37 profiles (an interim 0.7.72 schema) predate it; a
# stored full_auto_store_graphic_cover "hold" now means the whole-track hold.
V0772B_PROFILE_FIELDS = frozenset({"full_auto_store_graphic_album_change"})
_V37_PORTABLE_FIELDS = tuple(
    field for field in _V38_PORTABLE_FIELDS if field not in V0772B_PROFILE_FIELDS
)
# 0.7.72: the scheduled update checks. v36 profiles (0.7.71) predate them.
V0772A_PROFILE_FIELDS = frozenset({"update_check_schedule", "update_check_releases"})
_V36_PORTABLE_FIELDS = tuple(
    field for field in _V37_PORTABLE_FIELDS if field not in V0772A_PROFILE_FIELDS
)
_V35_PORTABLE_FIELDS = (
    *(field for field in _V36_PORTABLE_FIELDS if field not in V0771A_PROFILE_FIELDS),
    RETIRED_STALE_HOLDS_FIELD,
)
# Profiles that name the retired field (0.7.70's v34 and v35).
_STALE_HOLDS_PROFILE_SCHEMAS = frozenset({_V35_PROFILE_SCHEMA, _V34_PROFILE_SCHEMA})
# 0.7.70: v34 profiles (an interim 0.7.70 schema) predate the candidate-free cover-only writes of
# Full Auto, the compilation-sleeve folder art moved to managed recovery, the second delayed Plex
# poster check and the linked Discogs releases and Discogs single search for singles.
_V34_PORTABLE_FIELDS = tuple(
    field
    for field in _V35_PORTABLE_FIELDS
    if field
    not in {
        "full_auto_cover_only_without_candidate",
        "full_auto_quarantine_compilation_folder_art",
        "plex_second_poster_recheck",
        "artwork_linked_discogs_for_singles",
        "artwork_discogs_single_search",
    }
)
# 0.7.70: v33 profiles (0.7.69) predate the durable reviewer decisions' settings.
_V33_PORTABLE_FIELDS = tuple(
    field
    for field in _V34_PORTABLE_FIELDS
    if field
    not in {
        "reviewer_decisions_in_full_auto",
        "reviewer_decision_stale_holds",
        "reviewer_decision_covers_in_full_auto",
        "reviewer_decisions_close_research",
    }
)
# 0.7.69: v32 profiles (an interim 0.7.69 schema) predate the edition-aware cover ranking, the
# reviewed-cover store and cover-only retry, the Various Artists originals' verification and the
# compilation-album and single-as-album guards of Full Auto.
_V32_PORTABLE_FIELDS = tuple(
    field
    for field in _V33_PORTABLE_FIELDS
    if field
    not in {
        "artwork_edition_ranking",
        "full_auto_reviewed_cover_store",
        "full_auto_reviewed_cover_retry",
        "full_auto_verify_va_originals",
        "full_auto_hold_compilation_albums",
        "full_auto_single_album_proof",
    }
)
# 0.7.69: v31 profiles (0.7.68) predate the Plex scan-activity end and parent-folder scans,
# the per-provider rates and the MusicBrainz fixed-id cache retention.
_V31_PORTABLE_FIELDS = tuple(
    field
    for field in _V32_PORTABLE_FIELDS
    if field
    not in {
        "plex_scan_end_on_activity",
        "plex_scan_parent_min_siblings",
        "plex_scan_parent_max_subfolders",
        "musicbrainz_requests_per_second",
        "deezer_requests_per_second",
        "itunes_requests_per_second",
        "acoustid_requests_per_second",
        "musicbrainz_fixed_id_cache_days",
    }
)
# 0.7.68: v30 profiles (0.7.66-0.7.67) predate the Plex artist merge's spelling for two or more
# agent matches and the duplicate carry's compilation hold.
_V30_PORTABLE_FIELDS = tuple(
    field
    for field in _V31_PORTABLE_FIELDS
    if field
    not in {
        "plex_artist_merge_multi_match_spelling",
        "duplicate_copies_carry_skip_compilations",
    }
)
# 0.7.66: v29 profiles (0.7.65) predate the duplicate-copies whole-album and sync-backup settings.
_V29_PORTABLE_FIELDS = tuple(
    field
    for field in _V30_PORTABLE_FIELDS
    if field
    not in {
        "duplicate_copies_keep_whole_albums",
        "duplicate_copies_whole_album_min_tracks",
        "duplicate_copies_rank_sync_backups_last",
    }
)
# 0.7.65: v28 profiles (0.7.63-0.7.64) predate the linked-Discogs artwork default, the Plex
# artist merge's agent-matched canonical spelling and the reviewed cover of a held track.
_V28_PORTABLE_FIELDS = tuple(
    field
    for field in _V29_PORTABLE_FIELDS
    if field
    not in {
        "artwork_include_linked_discogs",
        "plex_artist_merge_agent_match_canonical",
        "full_auto_reviewed_cover_on_held_tracks",
    }
)
# 0.7.63: v27 profiles (0.7.62) predate the Plex artist merge and duplicate-copies folder
# settings.
_V27_PORTABLE_FIELDS = tuple(
    field
    for field in _V28_PORTABLE_FIELDS
    if field
    not in {"plex_artist_merge_require_canonical_tags", "duplicate_copies_prefer_fitting_folders"}
)
# 0.7.62: v26 profiles (0.7.61) predate the Plex artist repair settings.
_V26_PORTABLE_FIELDS = tuple(
    field
    for field in _V27_PORTABLE_FIELDS
    if field
    not in {
        "plex_artist_repair_lock_titles",
        "plex_artist_repair_unmatch_contradicting",
        "plex_artist_repair_refile_tracks",
        "plex_artist_repair_joint_credits",
    }
)
# 0.7.61: v25 profiles (0.7.60) predate the duplicate-copies settings.
_V25_PORTABLE_FIELDS = tuple(
    field
    for field in _V26_PORTABLE_FIELDS
    if field
    not in {
        "duplicate_copies_quality_order",
        "duplicate_copies_duration_tolerance_seconds",
        "duplicate_copies_required_proof",
        "duplicate_copies_carry_metadata",
        "duplicate_copies_max_hashed_gb",
        "duplicate_copies_album_scope",
    }
)
# 0.7.60: v24 profiles (0.7.59) predate the renderer's explicit file-name limits and the
# full-path limit.
_V24_PORTABLE_FIELDS = tuple(
    field
    for field in _V25_PORTABLE_FIELDS
    if field
    not in {
        "filename_max_characters",
        "filename_max_utf8_bytes",
        "path_length_limit",
    }
)
# 0.7.59: v23 profiles (0.7.58) predate the unification's all-field Plex sync and the
# progress-extended scan wait.
_V23_PORTABLE_FIELDS = tuple(
    field
    for field in _V24_PORTABLE_FIELDS
    if field
    not in {
        "artist_unify_plex_sync_all_fields",
        "plex_scan_progress_wait_seconds",
        "plex_scan_wait_max_seconds",
    }
)
# 0.7.58: v22 profiles (0.7.57) predate the Plex read retry.
_V22_PORTABLE_FIELDS = tuple(
    field
    for field in _V23_PORTABLE_FIELDS
    if field not in {"plex_read_retry_attempts", "plex_read_retry_seconds"}
)
# 0.7.57: v21 profiles (0.7.56) predate the copied-comment-frame repair.
_V21_PORTABLE_FIELDS = tuple(
    field for field in _V22_PORTABLE_FIELDS if field != "comment_frames_restore_trailer"
)
# 0.7.56: v20 profiles (0.7.55) predate restoring joined genres and ID3v1 comments.
_V20_PORTABLE_FIELDS = tuple(
    field
    for field in _V21_PORTABLE_FIELDS
    if field not in {"credits_restore_genres", "credits_restore_id3v1_comment"}
)
# 0.7.55: v19 profiles (0.7.54) predate the tag-write rehearsal, the failure-class isolation
# and approving reviewer values without research.
_V19_PORTABLE_FIELDS = tuple(
    field
    for field in _V20_PORTABLE_FIELDS
    if field
    not in {
        "rehearse_tag_writes",
        "isolate_failure_class",
        "approve_values_without_research",
    }
)
# 0.7.54: v18 profiles (0.7.46-0.7.53) predate the journal before-state and the automation
# token settings.
_V18_PORTABLE_FIELDS = tuple(
    field
    for field in _V19_PORTABLE_FIELDS
    if field
    not in {
        "journal_tag_before_state",
        "automation_token_file_enabled",
        "automation_playback_token_enabled",
        "automation_client_retry_seconds",
    }
)
# 0.7.46: v17 profiles (0.7.45) predate the artist-name canonical source.
_V17_PORTABLE_FIELDS = tuple(
    field for field in _V18_PORTABLE_FIELDS if field != "artist_name_canonical_source"
)
# 0.7.45: v16 profiles (0.7.42-0.7.44) predate the Plex playlist carry setting.
_V16_PORTABLE_FIELDS = tuple(
    field for field in _V17_PORTABLE_FIELDS if field != "plex_playlist_carry"
)
_V15_PORTABLE_FIELDS = tuple(
    field
    for field in _V16_PORTABLE_FIELDS
    if field
    not in {
        "lossless_conversion_enabled",
        "lossless_conversion_replace_originals",
        "flac_compression_level",
    }
)
_V14_PORTABLE_FIELDS = tuple(
    field for field in _V15_PORTABLE_FIELDS if field != "truncated_frame_handling"
)
_V13_PORTABLE_FIELDS = tuple(
    field
    for field in _V14_PORTABLE_FIELDS
    if field not in {"album_change_track_numbers", "discogs_search_enabled"}
)
_V12_PORTABLE_FIELDS = tuple(
    field for field in _V13_PORTABLE_FIELDS if field != "full_auto_moderate_evidence"
)
_V11_PORTABLE_FIELDS = tuple(
    field for field in _V12_PORTABLE_FIELDS if field != "plex_empty_field_policy"
)
_V10_PORTABLE_FIELDS = tuple(field for field in _V11_PORTABLE_FIELDS if field != "backup_strategy")
_V9_PORTABLE_FIELDS = tuple(
    field
    for field in _V10_PORTABLE_FIELDS
    if field
    not in {
        "artwork_release_group_enabled",
        "artwork_local_sources_enabled",
        "artwork_plex_source_enabled",
        "fanarttv_enabled",
        "theaudiodb_enabled",
        "lastfm_enabled",
        "brave_image_search_enabled",
        "allow_web_artwork_in_full_auto",
        "artwork_max_parallel_sources",
    }
)
_V8_PORTABLE_FIELDS = tuple(
    field
    for field in _V9_PORTABLE_FIELDS
    if field not in {"plex_sync_mode", "plex_refresh_metadata"}
)
_V7_PORTABLE_FIELDS = tuple(
    field
    for field in _V8_PORTABLE_FIELDS
    if field not in {"full_auto_processing_enabled", "confirm_full_auto_processing"}
)
_V6_PORTABLE_FIELDS = tuple(
    field for field in _V7_PORTABLE_FIELDS if field != "featured_artist_join_style"
)
_V5_PORTABLE_FIELDS = tuple(
    field for field in _V6_PORTABLE_FIELDS if field != "recovery_min_free_percent"
)
_V4_PORTABLE_FIELDS = tuple(
    field for field in _V5_PORTABLE_FIELDS if field != "featured_artist_policy"
)
_V3_PORTABLE_FIELDS = tuple(
    field
    for field in _V4_PORTABLE_FIELDS
    if field not in {"recovery_limit_mode", "recovery_max_file_count", "recovery_max_bytes"}
)
_V2_PORTABLE_FIELDS = tuple(
    field for field in _V3_PORTABLE_FIELDS if field != "apply_changes_immediately"
)
_V1_PORTABLE_FIELDS = tuple(
    field for field in _V2_PORTABLE_FIELDS if field != "confirm_artwork_replacement"
)


class SettingsProfileError(RuntimeError):
    """A profile could not be imported or exported without ambiguity."""


class NewerSettingsProfileError(SettingsProfileError):
    """The file requires a newer reader."""


@dataclass(frozen=True, slots=True)
class SettingsProfileChange:
    field: str
    current_value: object
    imported_value: object


def turns_public_lookups_on(current: UserSettings, changed: UserSettings) -> bool:
    """Whether ``changed`` switches MusicBrainz on with no mirror address of its own."""

    return (
        changed.musicbrainz_enabled
        and not current.musicbrainz_enabled
        and changed.musicbrainz_mirror_url is None
    )


@dataclass(frozen=True, slots=True)
class SettingsProfilePreview:
    """Validated import preview; persistence still requires explicit confirmation."""

    settings: UserSettings
    changes: tuple[SettingsProfileChange, ...]
    preserved_local_fields: tuple[str, ...]
    # 0.8.59: the profile's choices a release retired, imported as their replacements.
    conversions: tuple[RetiredSettingValue, ...] = ()
    warnings: tuple[str, ...] = ()
    # 0.9.12: the unread mirror address kept MusicBrainz off. ``warnings`` has the translated text.
    musicbrainz_left_off: bool = False


@dataclass(frozen=True, slots=True)
class SettingsProfileExport:
    target: Path
    byte_count: int
    setting_count: int


class SettingsProfileService:
    """Export portable preferences and preview imports without secret values or paths."""

    @staticmethod
    def portable_document(settings: UserSettings) -> dict[str, object]:
        """Serialize only the preferences that travel with a settings profile."""

        return {
            "schema": PROFILE_SCHEMA,
            "application_version": __version__,
            "settings": settings.model_dump(include=set(_PORTABLE_FIELDS), mode="json"),
            # Keep the published profile envelope compatible with older readers. The
            # display preferences are outside the exported settings and survive imports.
            "preserved_on_import": sorted(_PROFILE_MACHINE_LOCAL_FIELDS),
        }

    def export(
        self,
        settings: UserSettings,
        target: Path,
        *,
        replace_existing: bool = False,
    ) -> SettingsProfileExport:
        destination = target.absolute()
        if destination.suffix.casefold() != ".json":
            raise SettingsProfileError("Settings profiles require a .json filename.")
        if not destination.parent.is_dir() or destination.parent.is_symlink():
            raise SettingsProfileError("The profile destination directory is unavailable.")
        if destination.is_symlink():
            raise SettingsProfileError("A settings profile cannot replace a symbolic link.")
        if destination.exists() and not replace_existing:
            raise SettingsProfileError("The profile destination already exists.")
        document = self.portable_document(settings)
        encoded = (
            json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
        if len(encoded) > _MAXIMUM_PROFILE_BYTES:
            raise SettingsProfileError("The generated settings profile is unexpectedly large.")
        temporary = destination.with_name(
            bounded_operation_name(
                stem=destination.name,
                token=uuid.uuid4().hex,
                marker="tmp",
                parent=destination.parent,
            )
        )
        try:
            with temporary.open("xb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            if replace_existing:
                os.replace(temporary, destination)
            else:
                try:
                    os.link(temporary, destination)
                except FileExistsError as exc:
                    raise SettingsProfileError(
                        "The profile destination was occupied concurrently."
                    ) from exc
                except OSError as exc:
                    raise SettingsProfileError(
                        "The destination filesystem could not promote the profile safely."
                    ) from exc
                temporary.unlink()
        except (OSError, SettingsProfileError):
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise
        return SettingsProfileExport(
            target=destination,
            byte_count=len(encoded),
            setting_count=len(_PORTABLE_FIELDS),
        )

    def preview_import(
        self, source: Path, current: UserSettings, *, mirror_unread: bool = False
    ) -> SettingsProfilePreview:
        return self.preview_document(
            self.read_document(source), current, mirror_unread=mirror_unread
        )

    @staticmethod
    def read_document(source: Path) -> object:
        """Read and parse a profile file, without judging it against any settings (0.8.64: an
        import reads the file before its write transaction, then previews it there)."""

        path = source.absolute()
        if path.suffix.casefold() != ".json":
            raise SettingsProfileError("Settings profiles require a .json filename.")
        if path.is_symlink() or not path.is_file():
            raise SettingsProfileError("The selected settings profile is unavailable or indirect.")
        try:
            size = path.stat().st_size
            if not 1 <= size <= _MAXIMUM_PROFILE_BYTES:
                raise SettingsProfileError("The settings profile has an invalid size.")
            payload = path.read_bytes()
        except OSError as exc:
            raise SettingsProfileError("The settings profile could not be read.") from exc
        try:
            document = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise SettingsProfileError("The settings profile is not valid UTF-8 JSON.") from exc
        return document

    def preview_document(
        self, document: object, current: UserSettings, *, mirror_unread: bool = False
    ) -> SettingsProfilePreview:
        """Validate an in-memory portable document using the same rules as file import.

        ``mirror_unread`` (0.9.12): the saved MusicBrainz mirror address can't be read
        (``UserSettingsRepository.mirror_unread``), so the profile may not turn MusicBrainz on.
        """

        imported, conversions = self._validated_settings(document, current)
        if imported.naming_template != current.naming_template:
            # 0.9.2: such as a part that only a newer BeatNeat knows.
            try:
                validate_naming_template(imported.naming_template)
            except NamingError as exc:
                raise SettingsProfileError(
                    f"The profile's path template does not work in this BeatNeat. {exc}"
                ) from exc
        warnings: tuple[str, ...] = ()
        if imported.lastfm_enabled and not current.lastfm_enabled:
            imported = imported.model_copy(update={"lastfm_enabled": False})
            warnings = ("Last.fm covers were left off. " + LASTFM_DESKTOP_CONFIRMATION,)
        left_off = mirror_unread and turns_public_lookups_on(current, imported)
        if left_off:
            from beatneat.ui.messages_pages import PROFILE_MIRROR

            imported = imported.model_copy(update={"musicbrainz_enabled": False})
            warnings += (PROFILE_MIRROR(),)
        changes = tuple(
            SettingsProfileChange(
                field=field,
                current_value=getattr(current, field),
                imported_value=getattr(imported, field),
            )
            for field in _PORTABLE_FIELDS
            if getattr(current, field) != getattr(imported, field)
        )
        return SettingsProfilePreview(
            settings=imported,
            changes=changes,
            preserved_local_fields=tuple(sorted(_MACHINE_LOCAL_FIELDS)),
            conversions=conversions,
            warnings=warnings,
            musicbrainz_left_off=left_off,
        )

    def comparison_settings(self, document: object) -> UserSettings:
        """Compare with the saved preferences, including choices an import cannot activate."""
        settings, _ = self._validated_settings(document, UserSettings())
        return settings

    @staticmethod
    def _validated_settings(
        document: object, current: UserSettings
    ) -> tuple[UserSettings, tuple[RetiredSettingValue, ...]]:
        if not isinstance(document, dict) or set(document) != {
            "schema",
            "application_version",
            "settings",
            "preserved_on_import",
        }:
            raise SettingsProfileError("The settings profile document shape is invalid.")
        schema = document["schema"]
        if not isinstance(schema, str) or schema not in {
            PROFILE_SCHEMA,
            _V118_PROFILE_SCHEMA,
            _V117_PROFILE_SCHEMA,
            _V116_PROFILE_SCHEMA,
            _V115_PROFILE_SCHEMA,
            _V114_PROFILE_SCHEMA,
            _V113_PROFILE_SCHEMA,
            _V112_PROFILE_SCHEMA,
            _V111_PROFILE_SCHEMA,
            _V110_PROFILE_SCHEMA,
            _V109_PROFILE_SCHEMA,
            _V108_PROFILE_SCHEMA,
            _V107_PROFILE_SCHEMA,
            _V106_PROFILE_SCHEMA,
            _V105_PROFILE_SCHEMA,
            _V104_PROFILE_SCHEMA,
            _V103_PROFILE_SCHEMA,
            _V102_PROFILE_SCHEMA,
            _V101_PROFILE_SCHEMA,
            _V100_PROFILE_SCHEMA,
            _V99_PROFILE_SCHEMA,
            _V98_PROFILE_SCHEMA,
            _V97_PROFILE_SCHEMA,
            _V96_PROFILE_SCHEMA,
            _V95_PROFILE_SCHEMA,
            _V85_PROFILE_SCHEMA,
            _V94_PROFILE_SCHEMA,
            _V93_PROFILE_SCHEMA,
            _V92_PROFILE_SCHEMA,
            _V91_PROFILE_SCHEMA,
            _V90_PROFILE_SCHEMA,
            _V89_PROFILE_SCHEMA,
            _V88_PROFILE_SCHEMA,
            _V87_PROFILE_SCHEMA,
            _V86_PROFILE_SCHEMA,
            _V84_PROFILE_SCHEMA,
            _V83_PROFILE_SCHEMA,
            _V82_PROFILE_SCHEMA,
            _V81_PROFILE_SCHEMA,
            _V80_PROFILE_SCHEMA,
            _V79_PROFILE_SCHEMA,
            _V78_PROFILE_SCHEMA,
            _V77_PROFILE_SCHEMA,
            _V76_PROFILE_SCHEMA,
            _V75_PROFILE_SCHEMA,
            _V74_PROFILE_SCHEMA,
            _V73_PROFILE_SCHEMA,
            _V72_PROFILE_SCHEMA,
            _V71_PROFILE_SCHEMA,
            _V70_PROFILE_SCHEMA,
            _V69_PROFILE_SCHEMA,
            _V68_PROFILE_SCHEMA,
            _V67_PROFILE_SCHEMA,
            _V66_PROFILE_SCHEMA,
            _V65_PROFILE_SCHEMA,
            _V64_PROFILE_SCHEMA,
            _V63_PROFILE_SCHEMA,
            _V62_PROFILE_SCHEMA,
            _V61_PROFILE_SCHEMA,
            _V60_PROFILE_SCHEMA,
            _V59_PROFILE_SCHEMA,
            _V58_PROFILE_SCHEMA,
            _V57_PROFILE_SCHEMA,
            _V56_PROFILE_SCHEMA,
            _V55_PROFILE_SCHEMA,
            _V54_PROFILE_SCHEMA,
            _V53_PROFILE_SCHEMA,
            _V52_PROFILE_SCHEMA,
            _V51_PROFILE_SCHEMA,
            _V50_PROFILE_SCHEMA,
            _V49_PROFILE_SCHEMA,
            _V48_PROFILE_SCHEMA,
            _V47_PROFILE_SCHEMA,
            _V46_PROFILE_SCHEMA,
            _V45_PROFILE_SCHEMA,
            _V44_PROFILE_SCHEMA,
            _V43_PROFILE_SCHEMA,
            _V41_PROFILE_SCHEMA,
            _V40_PROFILE_SCHEMA,
            _V39_PROFILE_SCHEMA,
            _V38_PROFILE_SCHEMA,
            _V37_PROFILE_SCHEMA,
            _V36_PROFILE_SCHEMA,
            _V35_PROFILE_SCHEMA,
            _V34_PROFILE_SCHEMA,
            _V33_PROFILE_SCHEMA,
            _V32_PROFILE_SCHEMA,
            _V31_PROFILE_SCHEMA,
            _V30_PROFILE_SCHEMA,
            _V29_PROFILE_SCHEMA,
            _V28_PROFILE_SCHEMA,
            _V27_PROFILE_SCHEMA,
            _V26_PROFILE_SCHEMA,
            _V25_PROFILE_SCHEMA,
            _V24_PROFILE_SCHEMA,
            _V23_PROFILE_SCHEMA,
            _V22_PROFILE_SCHEMA,
            _V21_PROFILE_SCHEMA,
            _V20_PROFILE_SCHEMA,
            _V19_PROFILE_SCHEMA,
            _V18_PROFILE_SCHEMA,
            _V17_PROFILE_SCHEMA,
            _V16_PROFILE_SCHEMA,
            _V15_PROFILE_SCHEMA,
            _V14_PROFILE_SCHEMA,
            _V13_PROFILE_SCHEMA,
            _V12_PROFILE_SCHEMA,
            _V11_PROFILE_SCHEMA,
            _V9_PROFILE_SCHEMA,
            _V10_PROFILE_SCHEMA,
            _V8_PROFILE_SCHEMA,
            _V7_PROFILE_SCHEMA,
            _V6_PROFILE_SCHEMA,
            _V5_PROFILE_SCHEMA,
            _V4_PROFILE_SCHEMA,
            _V3_PROFILE_SCHEMA,
            _V2_PROFILE_SCHEMA,
            _V1_PROFILE_SCHEMA,
        }:
            prefix, version = PROFILE_SCHEMA.rsplit("v", 1)
            if isinstance(schema, str) and schema.startswith(prefix + "v"):
                # Compare decimal strings without parsing an unbounded file value as an int.
                number = schema[len(prefix) + 1 :].lstrip("0")
                if (
                    number.isascii()
                    and number.isdecimal()
                    and (len(number), number) > (len(version), version)
                ):
                    raise NewerSettingsProfileError(
                        "This settings file comes from a newer BeatNeat. Nothing was changed. "
                        "Please update BeatNeat and open the file again."
                    )
            raise SettingsProfileError("The settings profile schema is unsupported.")
        application_version = document["application_version"]
        if not isinstance(application_version, str) or not 1 <= len(application_version) <= 32:
            raise SettingsProfileError("The profile application version is invalid.")
        values = document["settings"]
        expected_fields = (
            _V1_PORTABLE_FIELDS
            if schema == _V1_PROFILE_SCHEMA
            else _V2_PORTABLE_FIELDS
            if schema == _V2_PROFILE_SCHEMA
            else _V3_PORTABLE_FIELDS
            if schema == _V3_PROFILE_SCHEMA
            else _V4_PORTABLE_FIELDS
            if schema == _V4_PROFILE_SCHEMA
            else _V5_PORTABLE_FIELDS
            if schema == _V5_PROFILE_SCHEMA
            else _V6_PORTABLE_FIELDS
            if schema == _V6_PROFILE_SCHEMA
            else _V7_PORTABLE_FIELDS
            if schema == _V7_PROFILE_SCHEMA
            else _V8_PORTABLE_FIELDS
            if schema == _V8_PROFILE_SCHEMA
            else _V9_PORTABLE_FIELDS
            if schema == _V9_PROFILE_SCHEMA
            else _V10_PORTABLE_FIELDS
            if schema == _V10_PROFILE_SCHEMA
            else _V11_PORTABLE_FIELDS
            if schema == _V11_PROFILE_SCHEMA
            else _V12_PORTABLE_FIELDS
            if schema == _V12_PROFILE_SCHEMA
            else _V13_PORTABLE_FIELDS
            if schema == _V13_PROFILE_SCHEMA
            else _V14_PORTABLE_FIELDS
            if schema == _V14_PROFILE_SCHEMA
            else _V15_PORTABLE_FIELDS
            if schema == _V15_PROFILE_SCHEMA
            else _V16_PORTABLE_FIELDS
            if schema == _V16_PROFILE_SCHEMA
            else _V17_PORTABLE_FIELDS
            if schema == _V17_PROFILE_SCHEMA
            else _V18_PORTABLE_FIELDS
            if schema == _V18_PROFILE_SCHEMA
            else _V19_PORTABLE_FIELDS
            if schema == _V19_PROFILE_SCHEMA
            else _V20_PORTABLE_FIELDS
            if schema == _V20_PROFILE_SCHEMA
            else _V21_PORTABLE_FIELDS
            if schema == _V21_PROFILE_SCHEMA
            else _V22_PORTABLE_FIELDS
            if schema == _V22_PROFILE_SCHEMA
            else _V23_PORTABLE_FIELDS
            if schema == _V23_PROFILE_SCHEMA
            else _V24_PORTABLE_FIELDS
            if schema == _V24_PROFILE_SCHEMA
            else _V25_PORTABLE_FIELDS
            if schema == _V25_PROFILE_SCHEMA
            else _V26_PORTABLE_FIELDS
            if schema == _V26_PROFILE_SCHEMA
            else _V27_PORTABLE_FIELDS
            if schema == _V27_PROFILE_SCHEMA
            else _V28_PORTABLE_FIELDS
            if schema == _V28_PROFILE_SCHEMA
            else _V29_PORTABLE_FIELDS
            if schema == _V29_PROFILE_SCHEMA
            else _V30_PORTABLE_FIELDS
            if schema == _V30_PROFILE_SCHEMA
            else _V31_PORTABLE_FIELDS
            if schema == _V31_PROFILE_SCHEMA
            else _V32_PORTABLE_FIELDS
            if schema == _V32_PROFILE_SCHEMA
            else _V33_PORTABLE_FIELDS
            if schema == _V33_PROFILE_SCHEMA
            else _V34_PORTABLE_FIELDS
            if schema == _V34_PROFILE_SCHEMA
            else _V35_PORTABLE_FIELDS
            if schema == _V35_PROFILE_SCHEMA
            else _V36_PORTABLE_FIELDS
            if schema == _V36_PROFILE_SCHEMA
            else _V37_PORTABLE_FIELDS
            if schema == _V37_PROFILE_SCHEMA
            else _V38_PORTABLE_FIELDS
            if schema == _V38_PROFILE_SCHEMA
            else _V39_PORTABLE_FIELDS
            if schema == _V39_PROFILE_SCHEMA
            else _V40_PORTABLE_FIELDS
            if schema == _V40_PROFILE_SCHEMA
            else _V41_PORTABLE_FIELDS
            if schema == _V41_PROFILE_SCHEMA
            else _V43_PORTABLE_FIELDS
            if schema == _V43_PROFILE_SCHEMA
            else _V44_PORTABLE_FIELDS
            if schema == _V44_PROFILE_SCHEMA
            else _V45_PORTABLE_FIELDS
            if schema == _V45_PROFILE_SCHEMA
            else _V46_PORTABLE_FIELDS
            if schema == _V46_PROFILE_SCHEMA
            else _V47_PORTABLE_FIELDS
            if schema == _V47_PROFILE_SCHEMA
            else _V48_PORTABLE_FIELDS
            if schema == _V48_PROFILE_SCHEMA
            else _V49_PORTABLE_FIELDS
            if schema == _V49_PROFILE_SCHEMA
            else _V50_PORTABLE_FIELDS
            if schema == _V50_PROFILE_SCHEMA
            else _V51_PORTABLE_FIELDS
            if schema == _V51_PROFILE_SCHEMA
            else _V52_PORTABLE_FIELDS
            if schema == _V52_PROFILE_SCHEMA
            else _V53_PORTABLE_FIELDS
            if schema == _V53_PROFILE_SCHEMA
            else _V54_PORTABLE_FIELDS
            if schema == _V54_PROFILE_SCHEMA
            else _V55_PORTABLE_FIELDS
            if schema == _V55_PROFILE_SCHEMA
            else _V56_PORTABLE_FIELDS
            if schema == _V56_PROFILE_SCHEMA
            else _V57_PORTABLE_FIELDS
            if schema == _V57_PROFILE_SCHEMA
            else _V58_PORTABLE_FIELDS
            if schema == _V58_PROFILE_SCHEMA
            else _V59_PORTABLE_FIELDS
            if schema == _V59_PROFILE_SCHEMA
            else _V60_PORTABLE_FIELDS
            if schema == _V60_PROFILE_SCHEMA
            else _V61_PORTABLE_FIELDS
            if schema == _V61_PROFILE_SCHEMA
            else _V62_PORTABLE_FIELDS
            if schema == _V62_PROFILE_SCHEMA
            else _V63_PORTABLE_FIELDS
            if schema == _V63_PROFILE_SCHEMA
            else _V64_PORTABLE_FIELDS
            if schema == _V64_PROFILE_SCHEMA
            else _V65_PORTABLE_FIELDS
            if schema == _V65_PROFILE_SCHEMA
            else _V66_PORTABLE_FIELDS
            if schema == _V66_PROFILE_SCHEMA
            else _V67_PORTABLE_FIELDS
            if schema == _V67_PROFILE_SCHEMA
            else _V68_PORTABLE_FIELDS
            if schema == _V68_PROFILE_SCHEMA
            else _V69_PORTABLE_FIELDS
            if schema == _V69_PROFILE_SCHEMA
            else _V70_PORTABLE_FIELDS
            if schema == _V70_PROFILE_SCHEMA
            else _V71_PORTABLE_FIELDS
            if schema == _V71_PROFILE_SCHEMA
            else _V72_PORTABLE_FIELDS
            if schema == _V72_PROFILE_SCHEMA
            else _V73_PORTABLE_FIELDS
            if schema == _V73_PROFILE_SCHEMA
            else _V74_PORTABLE_FIELDS
            if schema == _V74_PROFILE_SCHEMA
            else _V75_PORTABLE_FIELDS
            if schema == _V75_PROFILE_SCHEMA
            else _V76_PORTABLE_FIELDS
            if schema == _V76_PROFILE_SCHEMA
            else _V77_PORTABLE_FIELDS
            if schema == _V77_PROFILE_SCHEMA
            else _V78_PORTABLE_FIELDS
            if schema == _V78_PROFILE_SCHEMA
            else _V79_PORTABLE_FIELDS
            if schema == _V79_PROFILE_SCHEMA
            else _V80_PORTABLE_FIELDS
            if schema == _V80_PROFILE_SCHEMA
            else _V81_PORTABLE_FIELDS
            if schema == _V81_PROFILE_SCHEMA
            else _V82_PORTABLE_FIELDS
            if schema == _V82_PROFILE_SCHEMA
            else _V83_PORTABLE_FIELDS
            if schema == _V83_PROFILE_SCHEMA
            else _V84_PORTABLE_FIELDS
            if schema == _V84_PROFILE_SCHEMA
            else _V85_PORTABLE_FIELDS
            if schema == _V85_PROFILE_SCHEMA
            else _V86_PORTABLE_FIELDS
            if schema == _V86_PROFILE_SCHEMA
            else _V87_PORTABLE_FIELDS
            if schema == _V87_PROFILE_SCHEMA
            else _V88_PORTABLE_FIELDS
            if schema == _V88_PROFILE_SCHEMA
            else _V89_PORTABLE_FIELDS
            if schema == _V89_PROFILE_SCHEMA
            else _V90_PORTABLE_FIELDS
            if schema == _V90_PROFILE_SCHEMA
            else _V91_PORTABLE_FIELDS
            if schema == _V91_PROFILE_SCHEMA
            else _V93_PORTABLE_FIELDS
            if schema in {_V92_PROFILE_SCHEMA, _V93_PROFILE_SCHEMA}
            else _V94_PORTABLE_FIELDS
            if schema == _V94_PROFILE_SCHEMA
            else _V95_PORTABLE_FIELDS
            if schema == _V95_PROFILE_SCHEMA
            else _V96_PORTABLE_FIELDS
            if schema == _V96_PROFILE_SCHEMA
            else _V97_PORTABLE_FIELDS
            if schema == _V97_PROFILE_SCHEMA
            else _V98_PORTABLE_FIELDS
            if schema == _V98_PROFILE_SCHEMA
            else _V99_PORTABLE_FIELDS
            if schema == _V99_PROFILE_SCHEMA
            else _V100_PORTABLE_FIELDS
            if schema == _V100_PROFILE_SCHEMA
            else _V101_PORTABLE_FIELDS
            if schema == _V101_PROFILE_SCHEMA
            else _V102_PORTABLE_FIELDS
            if schema == _V102_PROFILE_SCHEMA
            else _V103_PORTABLE_FIELDS
            if schema == _V103_PROFILE_SCHEMA
            else _V104_PORTABLE_FIELDS
            if schema == _V104_PROFILE_SCHEMA
            else _V105_PORTABLE_FIELDS
            if schema == _V105_PROFILE_SCHEMA
            else _V106_PORTABLE_FIELDS
            if schema == _V106_PROFILE_SCHEMA
            else _V107_PORTABLE_FIELDS
            if schema == _V107_PROFILE_SCHEMA
            else _V108_PORTABLE_FIELDS
            if schema == _V108_PROFILE_SCHEMA
            else _V109_PORTABLE_FIELDS
            if schema == _V109_PROFILE_SCHEMA
            else _V110_PORTABLE_FIELDS
            if schema == _V110_PROFILE_SCHEMA
            else _V111_PORTABLE_FIELDS
            if schema == _V111_PROFILE_SCHEMA
            else _V112_PORTABLE_FIELDS
            if schema == _V112_PROFILE_SCHEMA
            else _V113_PORTABLE_FIELDS
            if schema == _V113_PROFILE_SCHEMA
            else _V114_PORTABLE_FIELDS
            if schema == _V114_PROFILE_SCHEMA
            else _V115_PORTABLE_FIELDS
            if schema == _V115_PROFILE_SCHEMA
            else _V116_PORTABLE_FIELDS
            if schema == _V116_PROFILE_SCHEMA
            else _V117_PORTABLE_FIELDS
            if schema == _V117_PROFILE_SCHEMA
            else _V118_PORTABLE_FIELDS
            if schema == _V118_PROFILE_SCHEMA
            else _PORTABLE_FIELDS
        )
        if schema == _V118_PROFILE_SCHEMA and isinstance(values, dict):
            # 0.9.11 and 0.9.12 both wrote v118.
            expected_fields = tuple(
                field
                for field in expected_fields
                if field in values or field not in V0912_TOOL_PROFILE_FIELDS
            )
        if not isinstance(values, dict) or set(values) != set(expected_fields):
            raise SettingsProfileError("The portable settings field set is incomplete or unknown.")
        local_fields = (
            _MACHINE_LOCAL_FIELDS
            if schema
            in {
                PROFILE_SCHEMA,
                _V118_PROFILE_SCHEMA,
                _V117_PROFILE_SCHEMA,
                _V116_PROFILE_SCHEMA,
                _V115_PROFILE_SCHEMA,
                _V114_PROFILE_SCHEMA,
                _V113_PROFILE_SCHEMA,
                _V112_PROFILE_SCHEMA,
                _V111_PROFILE_SCHEMA,
                _V110_PROFILE_SCHEMA,
                _V109_PROFILE_SCHEMA,
                _V108_PROFILE_SCHEMA,
                _V107_PROFILE_SCHEMA,
                _V106_PROFILE_SCHEMA,
                _V105_PROFILE_SCHEMA,
                _V104_PROFILE_SCHEMA,
                _V103_PROFILE_SCHEMA,
                _V102_PROFILE_SCHEMA,
                _V101_PROFILE_SCHEMA,
            }
            else _V100_MACHINE_LOCAL_FIELDS
            if schema in {_V100_PROFILE_SCHEMA, _V99_PROFILE_SCHEMA}
            else _V98_MACHINE_LOCAL_FIELDS
            if schema == _V98_PROFILE_SCHEMA
            else _V97_MACHINE_LOCAL_FIELDS
            if schema == _V97_PROFILE_SCHEMA
            else _V96_MACHINE_LOCAL_FIELDS
            if schema
            in {_V96_PROFILE_SCHEMA, _V95_PROFILE_SCHEMA, _V94_PROFILE_SCHEMA, _V93_PROFILE_SCHEMA}
            else _V92_MACHINE_LOCAL_FIELDS
            if schema in {_V92_PROFILE_SCHEMA, _V91_PROFILE_SCHEMA, _V90_PROFILE_SCHEMA}
            else _V88_MACHINE_LOCAL_FIELDS
            if schema
            in {
                _V89_PROFILE_SCHEMA,
                _V88_PROFILE_SCHEMA,
                _V87_PROFILE_SCHEMA,
                _V86_PROFILE_SCHEMA,
                _V85_PROFILE_SCHEMA,
            }
            else _PRE_V85_MACHINE_LOCAL_FIELDS
            if schema == _V84_PROFILE_SCHEMA
            else _PRE_V83_MACHINE_LOCAL_FIELDS
        )
        if any(field in values for field in local_fields):
            raise SettingsProfileError("Machine paths and credential references are not portable.")
        preserved = document["preserved_on_import"]
        accepted_preservation = [
            # 0.8.57 accepted the expanded local display list as well as its export list.
            sorted(_V100_MACHINE_LOCAL_FIELDS | _LOCAL_DISPLAY_FIELDS),
            sorted(_V100_MACHINE_LOCAL_FIELDS | _V101_LOCAL_DISPLAY_FIELDS),
            sorted(
                _V100_MACHINE_LOCAL_FIELDS
                | (_LOCAL_DISPLAY_FIELDS - LIBRARY_VIEW_MACHINE_LOCAL_FIELDS)
            ),
            sorted(_V100_MACHINE_LOCAL_FIELDS),
            sorted(_V98_MACHINE_LOCAL_FIELDS),
            sorted(_V96_MACHINE_LOCAL_FIELDS),
            sorted(_V92_MACHINE_LOCAL_FIELDS),
            sorted(_V88_MACHINE_LOCAL_FIELDS),
            sorted(_PRE_V85_MACHINE_LOCAL_FIELDS),
            sorted(_PRE_V84_MACHINE_LOCAL_FIELDS),
            sorted(_PRE_V83_MACHINE_LOCAL_FIELDS),
            # Profiles of 0.8.35 and 0.8.36 recorded it without the 0.8.37 machine-local settings
            # (the AI evidence's Ollama models and address, the Full decode check's workers and
            # share pause, and the folders the comparison with backup copies reads).
            sorted(_PRE_V0837_MACHINE_LOCAL_FIELDS),
            # Profiles of 0.8.33 and 0.8.34 recorded it without the worker processes and lanes.
            sorted(_PRE_PARALLEL_MACHINE_LOCAL_FIELDS),
            # Profiles of 0.8.21 to 0.8.32 recorded it without the responsiveness monitor.
            sorted(_PRE_RESPONSIVENESS_MACHINE_LOCAL_FIELDS),
            # Profiles of 0.8.20 recorded it without the genre repair's mirror folders.
            sorted(_PRE_GENRE_MIRROR_MACHINE_LOCAL_FIELDS),
            # Profiles of 0.8.17 to 0.8.19 recorded it without the server restart at close.
            sorted(_PRE_SERVER_RESTART_MACHINE_LOCAL_FIELDS),
            # Profiles of 0.8.7 to 0.8.16 recorded it without the cache-space thresholds.
            sorted(_PRE_CACHE_SPACE_MACHINE_LOCAL_FIELDS),
            # Profiles of 0.7.98 to 0.8.6 recorded it without the Assistant's endpoint and model.
            sorted(_PRE_ASSISTANT_MACHINE_LOCAL_FIELDS),
            # 0.7.98: profiles of 0.7.97 recorded it without the Plex database folder.
            sorted(_PRE_PLEX_DATABASE_MACHINE_LOCAL_FIELDS),
            # 0.7.97: profiles of 0.7.96 recorded it without the speech add-on's settings.
            sorted(_PRE_SPEECH_ADDON_MACHINE_LOCAL_FIELDS),
            # 0.7.96: profiles of 0.7.95 recorded it without the speech recognition.
            sorted(_PRE_SPEECH_MACHINE_LOCAL_FIELDS),
            # 0.7.95: profiles of 0.7.93 and 0.7.94 recorded it without the SQLite library.
            sorted(_PRE_SQLITE_LIBRARY_MACHINE_LOCAL_FIELDS),
            # 0.7.93: profiles of 0.7.80 to 0.7.92 recorded it without the recovery usage checks.
            sorted(_PRE_RECOVERY_USAGE_MACHINE_LOCAL_FIELDS),
            # 0.7.80: profiles of 0.7.78 and 0.7.79 recorded it without the take-over times.
            sorted(_PRE_TAKEOVER_MACHINE_LOCAL_FIELDS),
            # 0.7.78: earlier profiles recorded the list without the mirror settings.
            sorted(_PRE_MIRROR_MACHINE_LOCAL_FIELDS),
            # 0.7.72: every earlier profile recorded the list without the GitHub token.
            sorted(_PRE_GITHUB_MACHINE_LOCAL_FIELDS),
        ]
        if schema in {
            PROFILE_SCHEMA,
            _V118_PROFILE_SCHEMA,
            _V117_PROFILE_SCHEMA,
            _V116_PROFILE_SCHEMA,
            _V115_PROFILE_SCHEMA,
            _V114_PROFILE_SCHEMA,
            _V113_PROFILE_SCHEMA,
            _V112_PROFILE_SCHEMA,
            _V111_PROFILE_SCHEMA,
            _V110_PROFILE_SCHEMA,
            _V109_PROFILE_SCHEMA,
            _V108_PROFILE_SCHEMA,
            _V107_PROFILE_SCHEMA,
            _V106_PROFILE_SCHEMA,
            _V105_PROFILE_SCHEMA,
            _V104_PROFILE_SCHEMA,
            _V103_PROFILE_SCHEMA,
            _V102_PROFILE_SCHEMA,
            _V101_PROFILE_SCHEMA,
        }:
            # v102 to v107 record v101's list: their new machine-local fields are kept on
            # import without being named in it.
            accepted_preservation.append(sorted(_PROFILE_MACHINE_LOCAL_FIELDS))
        if schema not in {
            PROFILE_SCHEMA,
            _V118_PROFILE_SCHEMA,
            _V117_PROFILE_SCHEMA,
            _V116_PROFILE_SCHEMA,
            _V115_PROFILE_SCHEMA,
            _V114_PROFILE_SCHEMA,
            _V113_PROFILE_SCHEMA,
            _V112_PROFILE_SCHEMA,
            _V111_PROFILE_SCHEMA,
            _V110_PROFILE_SCHEMA,
            _V109_PROFILE_SCHEMA,
            _V108_PROFILE_SCHEMA,
            _V107_PROFILE_SCHEMA,
            _V106_PROFILE_SCHEMA,
            _V105_PROFILE_SCHEMA,
            _V104_PROFILE_SCHEMA,
            _V103_PROFILE_SCHEMA,
            _V102_PROFILE_SCHEMA,
            _V101_PROFILE_SCHEMA,
            _V100_PROFILE_SCHEMA,
            _V99_PROFILE_SCHEMA,
            _V98_PROFILE_SCHEMA,
            _V97_PROFILE_SCHEMA,
            _V96_PROFILE_SCHEMA,
            _V95_PROFILE_SCHEMA,
            _V85_PROFILE_SCHEMA,
            _V94_PROFILE_SCHEMA,
            _V93_PROFILE_SCHEMA,
            _V92_PROFILE_SCHEMA,
            _V91_PROFILE_SCHEMA,
            _V90_PROFILE_SCHEMA,
            _V89_PROFILE_SCHEMA,
            _V88_PROFILE_SCHEMA,
            _V87_PROFILE_SCHEMA,
            _V86_PROFILE_SCHEMA,
            _V84_PROFILE_SCHEMA,
            _V83_PROFILE_SCHEMA,
            _V82_PROFILE_SCHEMA,
            _V81_PROFILE_SCHEMA,
            _V80_PROFILE_SCHEMA,
            _V79_PROFILE_SCHEMA,
            _V78_PROFILE_SCHEMA,
            _V77_PROFILE_SCHEMA,
            _V76_PROFILE_SCHEMA,
            _V75_PROFILE_SCHEMA,
            _V74_PROFILE_SCHEMA,
            _V73_PROFILE_SCHEMA,
            _V72_PROFILE_SCHEMA,
            _V71_PROFILE_SCHEMA,
            _V70_PROFILE_SCHEMA,
            _V69_PROFILE_SCHEMA,
            _V68_PROFILE_SCHEMA,
            _V67_PROFILE_SCHEMA,
            _V66_PROFILE_SCHEMA,
            _V65_PROFILE_SCHEMA,
            _V64_PROFILE_SCHEMA,
            _V63_PROFILE_SCHEMA,
            _V62_PROFILE_SCHEMA,
            _V61_PROFILE_SCHEMA,
            _V60_PROFILE_SCHEMA,
            _V59_PROFILE_SCHEMA,
            _V58_PROFILE_SCHEMA,
            _V57_PROFILE_SCHEMA,
            _V56_PROFILE_SCHEMA,
            _V55_PROFILE_SCHEMA,
            _V54_PROFILE_SCHEMA,
            _V53_PROFILE_SCHEMA,
            _V52_PROFILE_SCHEMA,
            _V51_PROFILE_SCHEMA,
            _V50_PROFILE_SCHEMA,
            _V49_PROFILE_SCHEMA,
            _V48_PROFILE_SCHEMA,
            _V47_PROFILE_SCHEMA,
            _V46_PROFILE_SCHEMA,
            _V45_PROFILE_SCHEMA,
            _V44_PROFILE_SCHEMA,
            _V43_PROFILE_SCHEMA,
            _V41_PROFILE_SCHEMA,
            _V40_PROFILE_SCHEMA,
            _V39_PROFILE_SCHEMA,
            _V38_PROFILE_SCHEMA,
            _V37_PROFILE_SCHEMA,
            _V36_PROFILE_SCHEMA,
            _V35_PROFILE_SCHEMA,
            _V34_PROFILE_SCHEMA,
            _V33_PROFILE_SCHEMA,
            _V32_PROFILE_SCHEMA,
            _V31_PROFILE_SCHEMA,
            _V30_PROFILE_SCHEMA,
            _V29_PROFILE_SCHEMA,
            _V28_PROFILE_SCHEMA,
            _V27_PROFILE_SCHEMA,
            _V26_PROFILE_SCHEMA,
        }:
            # 0.7.54-0.7.60 recorded the list without the 0.7.61 location priority.
            accepted_preservation.append(sorted(_V25_MACHINE_LOCAL_FIELDS))
        if schema not in {
            PROFILE_SCHEMA,
            _V118_PROFILE_SCHEMA,
            _V117_PROFILE_SCHEMA,
            _V116_PROFILE_SCHEMA,
            _V115_PROFILE_SCHEMA,
            _V114_PROFILE_SCHEMA,
            _V113_PROFILE_SCHEMA,
            _V112_PROFILE_SCHEMA,
            _V111_PROFILE_SCHEMA,
            _V110_PROFILE_SCHEMA,
            _V109_PROFILE_SCHEMA,
            _V108_PROFILE_SCHEMA,
            _V107_PROFILE_SCHEMA,
            _V106_PROFILE_SCHEMA,
            _V105_PROFILE_SCHEMA,
            _V104_PROFILE_SCHEMA,
            _V103_PROFILE_SCHEMA,
            _V102_PROFILE_SCHEMA,
            _V101_PROFILE_SCHEMA,
            _V100_PROFILE_SCHEMA,
            _V99_PROFILE_SCHEMA,
            _V98_PROFILE_SCHEMA,
            _V97_PROFILE_SCHEMA,
            _V96_PROFILE_SCHEMA,
            _V95_PROFILE_SCHEMA,
            _V85_PROFILE_SCHEMA,
            _V94_PROFILE_SCHEMA,
            _V93_PROFILE_SCHEMA,
            _V92_PROFILE_SCHEMA,
            _V91_PROFILE_SCHEMA,
            _V90_PROFILE_SCHEMA,
            _V89_PROFILE_SCHEMA,
            _V88_PROFILE_SCHEMA,
            _V87_PROFILE_SCHEMA,
            _V86_PROFILE_SCHEMA,
            _V84_PROFILE_SCHEMA,
            _V83_PROFILE_SCHEMA,
            _V82_PROFILE_SCHEMA,
            _V81_PROFILE_SCHEMA,
            _V80_PROFILE_SCHEMA,
            _V79_PROFILE_SCHEMA,
            _V78_PROFILE_SCHEMA,
            _V77_PROFILE_SCHEMA,
            _V76_PROFILE_SCHEMA,
            _V75_PROFILE_SCHEMA,
            _V74_PROFILE_SCHEMA,
            _V73_PROFILE_SCHEMA,
            _V72_PROFILE_SCHEMA,
            _V71_PROFILE_SCHEMA,
            _V70_PROFILE_SCHEMA,
            _V69_PROFILE_SCHEMA,
            _V68_PROFILE_SCHEMA,
            _V67_PROFILE_SCHEMA,
            _V66_PROFILE_SCHEMA,
            _V65_PROFILE_SCHEMA,
            _V64_PROFILE_SCHEMA,
            _V63_PROFILE_SCHEMA,
            _V62_PROFILE_SCHEMA,
            _V61_PROFILE_SCHEMA,
            _V60_PROFILE_SCHEMA,
            _V59_PROFILE_SCHEMA,
            _V58_PROFILE_SCHEMA,
            _V57_PROFILE_SCHEMA,
            _V56_PROFILE_SCHEMA,
            _V55_PROFILE_SCHEMA,
            _V54_PROFILE_SCHEMA,
            _V53_PROFILE_SCHEMA,
            _V52_PROFILE_SCHEMA,
            _V51_PROFILE_SCHEMA,
            _V50_PROFILE_SCHEMA,
            _V49_PROFILE_SCHEMA,
            _V48_PROFILE_SCHEMA,
            _V47_PROFILE_SCHEMA,
            _V46_PROFILE_SCHEMA,
            _V45_PROFILE_SCHEMA,
            _V44_PROFILE_SCHEMA,
            _V43_PROFILE_SCHEMA,
            _V41_PROFILE_SCHEMA,
            _V40_PROFILE_SCHEMA,
            _V39_PROFILE_SCHEMA,
            _V38_PROFILE_SCHEMA,
            _V37_PROFILE_SCHEMA,
            _V36_PROFILE_SCHEMA,
            _V35_PROFILE_SCHEMA,
            _V34_PROFILE_SCHEMA,
            _V33_PROFILE_SCHEMA,
            _V32_PROFILE_SCHEMA,
            _V31_PROFILE_SCHEMA,
            _V30_PROFILE_SCHEMA,
            _V29_PROFILE_SCHEMA,
            _V28_PROFILE_SCHEMA,
            _V27_PROFILE_SCHEMA,
            _V26_PROFILE_SCHEMA,
            _V25_PROFILE_SCHEMA,
            _V24_PROFILE_SCHEMA,
            _V23_PROFILE_SCHEMA,
            _V22_PROFILE_SCHEMA,
            _V21_PROFILE_SCHEMA,
            _V20_PROFILE_SCHEMA,
            _V19_PROFILE_SCHEMA,
        }:
            # 0.7.42-0.7.53 recorded the list without the 0.7.54 token files.
            accepted_preservation.append(sorted(_V18_MACHINE_LOCAL_FIELDS))
        if schema not in {
            PROFILE_SCHEMA,
            _V118_PROFILE_SCHEMA,
            _V117_PROFILE_SCHEMA,
            _V116_PROFILE_SCHEMA,
            _V115_PROFILE_SCHEMA,
            _V114_PROFILE_SCHEMA,
            _V113_PROFILE_SCHEMA,
            _V112_PROFILE_SCHEMA,
            _V111_PROFILE_SCHEMA,
            _V110_PROFILE_SCHEMA,
            _V109_PROFILE_SCHEMA,
            _V108_PROFILE_SCHEMA,
            _V107_PROFILE_SCHEMA,
            _V106_PROFILE_SCHEMA,
            _V105_PROFILE_SCHEMA,
            _V104_PROFILE_SCHEMA,
            _V103_PROFILE_SCHEMA,
            _V102_PROFILE_SCHEMA,
            _V101_PROFILE_SCHEMA,
            _V100_PROFILE_SCHEMA,
            _V99_PROFILE_SCHEMA,
            _V98_PROFILE_SCHEMA,
            _V97_PROFILE_SCHEMA,
            _V96_PROFILE_SCHEMA,
            _V95_PROFILE_SCHEMA,
            _V85_PROFILE_SCHEMA,
            _V94_PROFILE_SCHEMA,
            _V93_PROFILE_SCHEMA,
            _V92_PROFILE_SCHEMA,
            _V91_PROFILE_SCHEMA,
            _V90_PROFILE_SCHEMA,
            _V89_PROFILE_SCHEMA,
            _V88_PROFILE_SCHEMA,
            _V87_PROFILE_SCHEMA,
            _V86_PROFILE_SCHEMA,
            _V84_PROFILE_SCHEMA,
            _V83_PROFILE_SCHEMA,
            _V82_PROFILE_SCHEMA,
            _V81_PROFILE_SCHEMA,
            _V80_PROFILE_SCHEMA,
            _V79_PROFILE_SCHEMA,
            _V78_PROFILE_SCHEMA,
            _V77_PROFILE_SCHEMA,
            _V76_PROFILE_SCHEMA,
            _V75_PROFILE_SCHEMA,
            _V74_PROFILE_SCHEMA,
            _V73_PROFILE_SCHEMA,
            _V72_PROFILE_SCHEMA,
            _V71_PROFILE_SCHEMA,
            _V70_PROFILE_SCHEMA,
            _V69_PROFILE_SCHEMA,
            _V68_PROFILE_SCHEMA,
            _V67_PROFILE_SCHEMA,
            _V66_PROFILE_SCHEMA,
            _V65_PROFILE_SCHEMA,
            _V64_PROFILE_SCHEMA,
            _V63_PROFILE_SCHEMA,
            _V62_PROFILE_SCHEMA,
            _V61_PROFILE_SCHEMA,
            _V60_PROFILE_SCHEMA,
            _V59_PROFILE_SCHEMA,
            _V58_PROFILE_SCHEMA,
            _V57_PROFILE_SCHEMA,
            _V56_PROFILE_SCHEMA,
            _V55_PROFILE_SCHEMA,
            _V54_PROFILE_SCHEMA,
            _V53_PROFILE_SCHEMA,
            _V52_PROFILE_SCHEMA,
            _V51_PROFILE_SCHEMA,
            _V50_PROFILE_SCHEMA,
            _V49_PROFILE_SCHEMA,
            _V48_PROFILE_SCHEMA,
            _V47_PROFILE_SCHEMA,
            _V46_PROFILE_SCHEMA,
            _V45_PROFILE_SCHEMA,
            _V44_PROFILE_SCHEMA,
            _V43_PROFILE_SCHEMA,
            _V41_PROFILE_SCHEMA,
            _V40_PROFILE_SCHEMA,
            _V39_PROFILE_SCHEMA,
            _V38_PROFILE_SCHEMA,
            _V37_PROFILE_SCHEMA,
            _V36_PROFILE_SCHEMA,
            _V35_PROFILE_SCHEMA,
            _V34_PROFILE_SCHEMA,
            _V33_PROFILE_SCHEMA,
            _V32_PROFILE_SCHEMA,
            _V31_PROFILE_SCHEMA,
            _V30_PROFILE_SCHEMA,
            _V29_PROFILE_SCHEMA,
            _V28_PROFILE_SCHEMA,
            _V27_PROFILE_SCHEMA,
            _V26_PROFILE_SCHEMA,
            _V25_PROFILE_SCHEMA,
            _V24_PROFILE_SCHEMA,
            _V23_PROFILE_SCHEMA,
            _V22_PROFILE_SCHEMA,
            _V21_PROFILE_SCHEMA,
            _V20_PROFILE_SCHEMA,
            _V19_PROFILE_SCHEMA,
            _V18_PROFILE_SCHEMA,
            _V17_PROFILE_SCHEMA,
            _V16_PROFILE_SCHEMA,
        }:
            accepted_preservation.append(sorted(_V15_MACHINE_LOCAL_FIELDS))
        if preserved not in accepted_preservation:
            raise SettingsProfileError("The profile preservation policy is invalid.")
        if schema in _STALE_HOLDS_PROFILE_SCHEMAS:
            values = _retired_profile_values(values)
        # 0.8.59: a choice a release retired is imported as its replacement, and listed.
        conversions = retired_setting_values(values)
        merged = current.model_dump()
        merged.update(
            {field: value for field, value in values.items() if field not in _MACHINE_LOCAL_FIELDS}
        )
        try:
            imported = UserSettings.model_validate(merged)
        except ValueError as exc:
            raise SettingsProfileError("The settings profile contains invalid values.") from exc
        return imported, conversions


def _retired_profile_values(values: dict[str, object]) -> dict[str, object]:
    """A v34/v35 profile's values without 0.7.70's ``reviewer_decision_stale_holds`` (0.7.71).

    0.7.71 replaced it by ``reviewer_decision_stale_route`` and made "do not hold" the default.
    Every exported profile names the old field, so ``true`` (its old default) says nothing
    about a choice: the current value is kept. ``false`` (do not hold) is the ordinary route.
    """

    retired = values.get(RETIRED_STALE_HOLDS_FIELD)
    if not isinstance(retired, bool):
        raise SettingsProfileError("The settings profile contains invalid values.")
    mapped = {key: value for key, value in values.items() if key != RETIRED_STALE_HOLDS_FIELD}
    if retired is False:
        mapped["reviewer_decision_stale_route"] = "ordinary"
    return mapped


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result
