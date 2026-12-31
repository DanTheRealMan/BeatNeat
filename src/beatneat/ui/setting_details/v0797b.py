"""Explanations of the speech add-on, regroup verification, MPEG Layer II and Plex agent settings.

The speech add-on's machine-local device, compute type, threads and download policy; how long a
Plex regroup waits for Plex to settle a merge; mixed duplicate-album groups; MPEG Layer II audio
under an .mp3 name and its conversion bitrate; and Plex agent matches of same-named acts.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_MACHINE = "Machine-local: never in a settings profile; each computer keeps its own."

DETAILS: dict[str, SettingDetails] = {
    "content_speech_device": SettingDetails(
        decides=(
            "Where the speech add-on (faster-whisper, the pyproject extra `speech`) runs its "
            "model when Speech recognition of untitled clips is Local faster-whisper: on the "
            "CPU, on an NVIDIA GPU through CUDA, or wherever CTranslate2 finds one."
        ),
        options=(
            choice("cpu", "CPU · Recommended", "The processor; works on every computer."),
            choice(
                "cuda",
                "NVIDIA GPU (CUDA)",
                "Much faster, but needs an NVIDIA GPU with the CUDA and cuDNN libraries; "
                "transcription fails with a clear error without them.",
            ),
            choice("auto", "Automatic", "The GPU when CTranslate2 finds one, else the CPU."),
        ),
        default="CPU: it works on every computer and needs no GPU libraries.",
        example=(
            "On one desktop computer the cached large-v3 model transcribed a 6 s spoken test clip "
            "on the CPU with 8-bit weights in 33 s including the model load; later clips of the "
            "same audit reuse the loaded model."
        ),
        interactions=(
            "Works with Speech recognition precision and Speech recognition CPU threads. "
            f"16-bit floats need a GPU. {_MACHINE}"
        ),
        when_to_change="Choose NVIDIA GPU on a computer with CUDA for long clip lists.",
        safety=(
            "Only where the model runs changes; transcripts stay evidence for a reviewer and no "
            "audio leaves the computer."
        ),
    ),
    "content_speech_compute_type": SettingDetails(
        decides=(
            "The number format the speech model computes in (CTranslate2's compute type): 8-bit "
            "integer weights are smallest and fastest on a CPU; 16-bit floats suit a GPU."
        ),
        options=(
            choice(
                "int8", "8-bit integers · Recommended", "Fast on a CPU, about 1.5 GB for large-v3."
            ),
            choice(
                "int8_float16",
                "8-bit weights, 16-bit compute",
                "For a GPU: smaller than float16 with nearly its accuracy.",
            ),
            choice("float16", "16-bit floats", "For a GPU; refused on most CPUs."),
            choice(
                "float32",
                "32-bit floats",
                "The most precise and the slowest; about 6 GB for large-v3.",
            ),
            choice("default", "The model's own", "Whatever the converted model was saved with."),
        ),
        default="8-bit integers: the smallest and fastest format on the CPU, the default device.",
        example=(
            "A content audit transcribes untitled clips (radio station carts such as 'This is "
            "WKRP in Cincinnati', sound bites, a commercial) with large-v3 in 8-bit integers on "
            "the CPU; float32 needs about four times the memory."
        ),
        interactions=f"Works with Speech recognition device. {_MACHINE}",
        when_to_change="Choose 16-bit floats with an NVIDIA GPU.",
        safety="Only the computation changes; nothing is written to any file.",
    ),
    "content_speech_cpu_threads": SettingDetails(
        decides=(
            "At 8 on an 8-core computer a content audit's transcriptions use every core while a "
            "tranche beside it waits longer, and 0 keeps CTranslate2's default of 4 threads."
        ),
        options=(
            level("0 (default)", "CTranslate2's default (4 threads, or OMP_NUM_THREADS)."),
            level("1-64", "That many threads: more is faster up to the number of cores."),
        ),
        default="0: the library's default, which leaves room for BeatNeat's other work.",
        example=(
            "With 0 the model uses CTranslate2's default threads; 8 on an 8-core computer lets a "
            "content audit's transcriptions use every core, while a tranche running beside it "
            "then waits longer for the processor."
        ),
        interactions=f"Used when Speech recognition device is set to CPU. {_MACHINE}",
        when_to_change="Raise it when the content audit transcribes many clips while idle.",
        safety="Only the transcription speed changes; nothing is written to any file.",
    ),
    "content_speech_model_download": SettingDetails(
        decides=(
            "Whether faster-whisper may download a speech model that is not yet in this "
            "computer's Hugging Face cache (the model named in Speech recognition model). "
            "Off, the model is opened with local files only and a missing model is reported "
            "as unavailable."
        ),
        options=(
            choice(
                "never",
                "Never download · Recommended",
                "Only a model already on this computer is used; nothing is fetched at run time.",
            ),
            choice(
                "allow",
                "Allow a download",
                "A missing model is fetched once from the Hugging Face hub into the cache "
                "(large-v3 is about 3 GB) when a transcription first needs it.",
            ),
        ),
        default=(
            "Never: the speech add-on works offline by default and never downloads a model at run "
            "time."
        ),
        example=(
            "A computer with Systran/faster-whisper-large-v3 in "
            "%USERPROFILE%\\.cache\\huggingface\\hub uses large-v3 offline; naming medium.en is "
            "reported unavailable until it is cached or a download is allowed."
        ),
        interactions=(
            "Speech recognition status says whether the model is cached and what the "
            f"next step is. {_MACHINE}"
        ),
        when_to_change="Choose Allow a download once to fetch another model, then switch back.",
        safety=(
            "A download reaches only the Hugging Face hub and stores the model in the cache; no "
            "audio or library data is sent."
        ),
    ),
    "plex_regroup_verify_attempts": SettingDetails(
        decides=(
            "After a regroup (Regrouping Plex albums, the resync's and a tranche's regroup), "
            "Plex check looks this often for the album's tracks in one container before the "
            "regroup is journaled UNVERIFIED. Plex settles a merge a while after accepting it."
        ),
        options=(
            level("1", "Check once, at once."),
            level("4 (default)", "Up to four checks, waiting between them."),
            level("2-10", "That many checks."),
        ),
        default="4 checks: with the 30 s delay, up to 90 s of waiting before UNVERIFIED.",
        example=(
            "A post-scan sweep merges six one-track containers of a sound-effects album. "
            "Checked once at once, the regroup is journaled UNVERIFIED ('Plex check still "
            "reports the tracks apart') although minutes later Plex check shows every track "
            "in one album; more checks give Plex that time."
        ),
        interactions=(
            "The wait between checks is Plex regroup: wait between checks, after Plex's "
            "library activity ended."
        ),
        when_to_change="Raise it on a slow or busy Plex server; lower it for quick tests.",
        safety=(
            "Only the verdict's timing changes; the merge itself and its Undo are the same, and "
            "an UNVERIFIED regroup can still be undone."
        ),
    ),
    "plex_regroup_verify_delay_seconds": SettingDetails(
        decides=(
            "With four checks 30 s apart, a merge Plex settles 50 s after accepting it is "
            "journaled MERGED at the third check instead of UNVERIFIED at the first, so Plex gets "
            "up to 90 s."
        ),
        options=(
            level("0", "No wait beyond Plex's activity."),
            level("30 s (default)", "Half a minute between checks."),
            level("1-300 s", "That many seconds."),
        ),
        default=(
            "30 s: Plex settles a merge a while after accepting it, and four checks 30 s apart "
            "give it up to 90 s."
        ),
        example=(
            "With 4 checks and 30 s, a merge Plex settles 50 s after accepting it is journaled "
            "MERGED at the third check instead of UNVERIFIED at the first."
        ),
        interactions="Used with Plex regroup: verification checks (one check: no wait).",
        when_to_change="Raise it when regroups are journaled UNVERIFIED but settle later.",
        safety="Only waiting changes; nothing else is sent to Plex.",
    ),
    "plex_album_consolidation_mixed_groups": SettingDetails(
        decides=(
            "How album consolidation treats a duplicate-album group whose containers sit in "
            "several folders while one folder holds two or more of them (a same-folder split "
            "beside copies elsewhere)."
        ),
        options=(
            choice(
                "same_folder_parts",
                "Merge each folder's containers · Recommended",
                "The containers sharing a folder are decided and merged as their own group; a "
                "container alone in another folder is listed in held_cross_folder and waits for "
                "the duplicates pass.",
            ),
            choice(
                "whole_group",
                "Decide the whole group",
                "The group is decided as one: merged across folders when nothing keeps it "
                "apart, else refused as a whole (the same-folder split stays).",
            ),
        ),
        default=(
            "Merge each folder's containers: the library policy merges only same-folder splits; "
            "cross-folder groups wait for the duplicates pass."
        ),
        example=(
            "'Blade Runner' sits in two containers in a New American Orchestra\\Blade Runner "
            "folder and in one in a Vangelis\\Blade Runner folder. Decided as a whole, the group "
            "is refused (two album artists) and the New American Orchestra split stays; merged "
            "per folder, its two containers merge and the Vangelis container waits."
        ),
        interactions=(
            "The stale-frames rewrite (Stale-frames rewrite: remaining splits) and Plex "
            "check's next step ask for scope same_folder, which merges same-folder parts "
            "whatever this says. A group whose containers all sit in different folders is "
            "decided as one either way."
        ),
        when_to_change=(
            "Choose Decide the whole group when the duplicate copies are resolved and every "
            "folder's album should become one container."
        ),
        safety=(
            "Every merge is journaled (Plex album duplicates journal) and verified; media "
            "files are never touched."
        ),
    ),
    "mp2_in_mp3_container": SettingDetails(
        decides=(
            "What happens to a file whose audio is MPEG Layer II under an .mp3 name (Finding "
            "files named as another format lists it as mpeg_layer_2): no MP3 writer takes it, "
            "so its decided tags cannot be written. MP2 in MP3 preview and confirmation apply "
            "this choice."
        ),
        options=(
            choice(
                "convert_to_mp3",
                "Convert to a real MP3 · Recommended",
                "Decoded with ffmpeg and encoded as MPEG Layer III with libmp3lame (MP2 "
                "conversion bitrate), the ID3 tag and cover copied frame for frame, the "
                "length (within 50 ms) and a clean decode verified; the original goes to "
                "the recovery folder and the conversion can be undone. Without libmp3lame, or "
                "when the audio does not decode, the file is renamed to .mp2 instead.",
            ),
            choice(
                "rename_to_mp2",
                "Rename to .mp2",
                "Only the extension changes (filename-only transaction with a verified backup, "
                "playlist carry and Undo); the audio stays Layer II.",
            ),
            choice("report", "Report only", "The preview lists the files; nothing changes."),
        ),
        default=(
            "Convert to a real MP3: the file keeps an .mp3 name and can take its decided tags; "
            "when it cannot be converted it is renamed to .mp2."
        ),
        example=(
            "Marty Stuart 'High On A Mountain Top' is MPEG-1 Layer II under .mp3, so its decided "
            "tags cannot be written: converted to a 320 kbps MP3 with its tags and cover, it can "
            "take them."
        ),
        interactions=(
            "The Layer III bitrate is MP2 conversion bitrate; ffmpeg is ffmpeg executable; "
            "the original's recovery folder is under Backup directory."
        ),
        when_to_change=(
            "Choose Rename to .mp2 to never re-encode lossy audio; Report only to decide file "
            "by file."
        ),
        safety=(
            "Nothing is ever deleted: the original MP2 stays in the recovery folder, an Undo puts "
            "it back byte for byte (the MP3 then goes to recovery); a file is never overwritten."
        ),
    ),
    "mp2_conversion_bitrate": SettingDetails(
        decides=(
            "The MPEG Layer III bitrate a Layer II file is converted at (MPEG Layer II under "
            ".mp3 = Convert to a real MP3). A lossy-to-lossy conversion loses a little; the "
            "higher the bitrate, the less."
        ),
        options=(
            choice(
                "cbr_320",
                "CBR 320 kbps · Recommended",
                "The most Layer III holds (160 kbps at MPEG-2 rates): at least the bitrate of "
                "every Layer II file up to 320 kbps, so the second generation loses the least.",
            ),
            choice(
                "match_source",
                "The source's bitrate",
                "The smallest standard Layer III bitrate at least the source's (192 kbps for a "
                "192 kbps MP2), capped at 320 kbps: smaller files, still never below the source.",
            ),
            choice(
                "vbr_v0",
                "LAME V0 (variable)",
                "LAME's highest-quality variable bitrate, about 245 kbps on average; can be "
                "below a 256-384 kbps source on simple passages.",
            ),
        ),
        default=(
            "CBR 320 kbps: never below the source's bitrate (Layer II files are 128-384 kbps) "
            "and the highest quality Layer III allows; the size grows by at most a few MB per "
            "song."
        ),
        example=(
            "A 192 kbps MPEG-1 Layer II song of 3:20 (4.8 MB) becomes a 7.9 MB MP3 at CBR 320, "
            "4.8 MB at the source's bitrate, about 6 MB at V0."
        ),
        interactions="Read only when MPEG Layer II under .mp3 converts.",
        when_to_change="Choose The source's bitrate to keep files small.",
        safety="Only the new file's bitrate changes; the original is kept in recovery.",
    ),
    "plex_agent_mismatch_detection": SettingDetails(
        decides=(
            "When Plex matches 'The Other Ones' to the Australian-German band of that name while "
            "the files name the Grateful Dead offshoot, the read-only audit reports a mismatch; "
            "Off returns nothing."
        ),
        options=(
            choice(
                "musicbrainz_ids",
                "Compare MusicBrainz ids · Recommended",
                "Reads each artist's agent guid and external ids and up to tag_reads of its "
                "files' tags; read-only.",
            ),
            choice("off", "Off", "The audit returns nothing."),
        ),
        default=(
            "Compare MusicBrainz ids: Plex's agent can match an artist to another act of the same "
            "name, and the files' MusicBrainz ids show it."
        ),
        example=(
            "Two bands share a name: Plex matches 'The Other Ones' (the Grateful Dead offshoot) "
            "to the Australian-German band of the same name; the files name the offshoot's "
            "MusicBrainz artist, so the audit reports a mismatch."
        ),
        interactions=(
            "How many files must agree is Plex agent mismatch: files that agree; the fix is "
            "Plex agent mismatch: fix."
        ),
        when_to_change="Choose Off to skip the check on a library Plex never mismatched.",
        safety="Read-only: Plex and the files are only read.",
    ),
    "plex_agent_mismatch_fix": SettingDetails(
        decides=(
            "How Plex artists agent mismatch preview and confirmation fix an artist whose "
            "agent match names another act: matched to the right agent entry, unmatched, or "
            "only reported. Every fix needs the preview's confirmation."
        ),
        options=(
            choice(
                "match_or_unmatch",
                "Match the right entry, else unmatch · Recommended",
                "Plex's Fix Match search is asked for the artist's name; the entry whose "
                "MusicBrainz id is the files' is matched, and without one the artist is "
                "unmatched (Plex then shows it from its tags, without another act's biography "
                "and photo).",
            ),
            choice("unmatch", "Unmatch", "Always remove the agent match."),
            choice("report", "Report only", "The preview lists the mismatches; nothing changes."),
        ),
        default="Match the right entry, else unmatch: the correct metadata when Plex has it.",
        example=(
            "'The Other Ones': the search lists two entries; the one carrying the offshoot's "
            "MusicBrainz id is matched. A reviewer can pick another listed entry with guids."
        ),
        interactions=(
            "The Plex artists agent mismatch journal records each fix. Undo asks Plex to restore "
            "the previous match if the journal has the artist's previous identifier and title."
        ),
        when_to_change="Choose Unmatch to keep only the tags' identity in Plex.",
        safety=(
            "Only the artist's Plex match changes. BeatNeat checks the result in Plex. Undo "
            "can fail if Plex refuses the old match or reports a different one. Media files "
            "are never touched."
        ),
    ),
    "plex_agent_mismatch_min_files": SettingDetails(
        decides=(
            "At the default 2 one stray file never decides, while three files naming the "
            "offshoot's MusicBrainz id, and none the band Plex matched, make a mismatch at 2 or 3 "
            "but not at 4. The files must name the same MusicBrainz artist id, with none carrying "
            "the agent's id and no other id as common."
        ),
        options=(
            level("1", "One tagged file is enough."),
            level("2 (default)", "Two files must agree."),
            level("3-50", "That many files."),
        ),
        default="2: one stray file never decides; most albums have several tagged files.",
        example=(
            "Three of 'The Other Ones' files name the offshoot's MusicBrainz id and none the "
            "band Plex matched: a mismatch at 2 or 3, not at 4."
        ),
        interactions="Read by Plex artists agent mismatch check and its preview.",
        when_to_change="Raise it to report only the clearest mismatches.",
        safety="Read-only: only the verdict changes; Plex and the files are only read.",
    ),
}

__all__ = ["DETAILS"]
