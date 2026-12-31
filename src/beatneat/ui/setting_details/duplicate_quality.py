"""Explanations of Settings > Library: the duplicate-quality model and the audio-quality analysis.

The model rows choose between the detailed and the basic ranking and tune the detailed model's
factors (order, bit rate band, VBR preference and credit, codec equivalence, transcode
sensitivity, clipping, quiet rips, dynamic range). The analysis rows decide how audio-quality
profiles are measured (decoding, seconds, workers) and what a preview reads without one.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_SAFETY = (
    "The quality model only orders copies already proven to be one recording; it never "
    "groups files, never deletes anything and never touches a file. A removal still needs "
    "its preview and confirmation (the settings are bound into it), sends the other "
    "copies to the Recycle Bin or the recovery folder with their Plex playlist "
    "entries carried to the kept copy, and Undo duplicate removal brings a run back. The "
    "format-class rule (Duplicate copies: formats) and Retain full albums (Duplicate "
    "copies: retain full albums) still apply after it."
)
_ANALYSIS_SAFETY = (
    "The analysis only reads files: ffmpeg decodes each one into memory and nothing is written "
    "beside it, and a removed copy in the recovery folder is read where it sits. The profiles live "
    "in the cache table `audio_quality_profiles` (migration 0073); deleting it only means files "
    "are analysed again. A preview or audit never stores what it reads."
)

DETAILS: dict[str, SettingDetails] = {
    "duplicate_copies_quality_model": SettingDetails(
        decides=(
            "How Library > Duplicates chooses the best copy of a recording within each "
            "format class. The detailed model compares the copies' audio-quality profiles "
            "(header facts such as VBR or CBR, the encoder and preset, the bit depth; and "
            "decoded measurements such as transcode signs, clipping, loudness, dynamic "
            "range, dropouts and decoder errors) factor by factor, each with a tie band, "
            "then the location priority and the tie-breaks. Read by the duplicate "
            "comparison, the duplicate removal preview and confirmation, the planned "
            "batches, the whole-album ranking and the past-removal preview and "
            "confirmation, on every interface (desktop Library > Duplicates, CLI, HTTP "
            "API, MCP)."
        ),
        options=(
            choice(
                "detailed",
                "Detailed: the quality profiles",
                (
                    "Each format class's copies pass the factors of Duplicate quality: "
                    "factors in order; a copy outside a factor's tie band of the best drops "
                    "out, and the group's reason names the factor and both values, for "
                    'example "Kept MP3 LAME 3.99.5 -V 0 VBR 245 kbps; removed MP3 CBR 256 '
                    'kbps, 30 decoder error(s): the kept copy has fewer decoder errors". A '
                    "copy that nobody analysed is neither better nor worse at a measured "
                    "step, and an analysed whole copy never goes for it by itself, so analyse "
                    "the files first (the audio analysis for files without profiles). A "
                    "DRM-protected copy never wins."
                ),
            ),
            choice(
                "basic",
                "Basic: lossless, bit rate, integrity",
                (
                    "The basic ranking: lossless first, then the effective bit rate and the "
                    "integrity verdict in the order Duplicate copies: audio quality sets, "
                    "then the location and tie-breaks. No profile is read, so a copy that "
                    "nobody analysed can win over a whole one. Choose it to go "
                    "back to the basic choice or to compare with an earlier report."
                ),
            ),
        ),
        default=(
            "Detailed: the choice weighs every measure that improves it for lossy and lossless "
            "copies alike (the lossless bit rate, VBR over non-VBR, the lossy bit rate, the "
            "audio level, MP3 file errors and more), not only the bit rate."
        ),
        example=(
            "Two copies of a song: a LAME -V 0 VBR file averaging 245 kbps and a CBR 256 kbps "
            "file whose decode reports 30 errors. Basic keeps the 256 kbps file (the higher bit "
            "rate) or refuses the group when the audit marked it damaged; detailed keeps the "
            "VBR file: the errors decide first, and even without them its VBR credit counts it "
            "as 306 kbps."
        ),
        interactions=(
            "Detailed reads Duplicate quality: factors, bit rate tie band, VBR preference "
            "and credit, codec equivalence, transcode sensitivity, clipping, quiet margin "
            "and dynamic range margin; the profiles come from the cache (Audio analysis: "
            "decode, seconds analysed) or what Audio analysis: in previews allows. Basic "
            "reads only Duplicate copies: audio quality. Both keep the format-class rule, "
            "Retain full albums and the location priority. The model is bound into every "
            "removal's confirmation."
        ),
        when_to_change=(
            "Keep detailed. Switch to basic to reproduce a decision of the basic ranking (for "
            "example in an earlier audit report), or while the library has no profiles yet and "
            "you want the basic choice rather than the header-only detailed one."
        ),
        safety=_SAFETY,
    ),
    "duplicate_copies_quality_factors": SettingDetails(
        decides=(
            "The order (and subset) of the detailed model's factors. Each factor holds fixed "
            "steps: integrity (the integrity verdict, then decoder errors and non-conformant "
            "frames by class and the FLAC MD5 check), completeness (missing audio, a cut-off "
            "start or end, dropouts, silent gaps), authenticity (a lossless file that ends "
            "early loses to a lossless copy that reaches higher), resolution (real stereo, the "
            "real bit depth and sample rate, a full lossy sample rate), "
            "bitrate (the MP3-equivalent bit rate within its tie band; for "
            "lossless only an unusually low rate counts), encoding (VBR, the encoder and preset, "
            "no upconversion, a FLAC MD5 signature), level (a quiet rip, clipping, dynamic "
            "range, DC offset) and fingerprint (agreement with the group's recording)."
        ),
        options=(
            level(
                "Order",
                "One factor per line (or comma-separated on the API), best first; the first factor "
                "on which copies differ beyond its band decides. Unknown or repeated names are "
                "refused.",
            ),
            level(
                "A subset",
                "A factor left out is not compared at all (the location and tie-breaks decide "
                "earlier). An empty list compares only DRM, the format class and the tie-breaks.",
            ),
        ),
        default=(
            "integrity, completeness, authenticity, resolution, bitrate, encoding, level, "
            "fingerprint: damage and missing audio first (a glitching copy is worse whatever its "
            "bit rate), then what the audio can hold (a transcode, the resolution, the bit "
            "rate), then how it was encoded, then the master's level (the less brick-walled, "
            "unclipped master wins when the copies are otherwise comparable)."
        ),
        interactions=(
            "Only the detailed model (Duplicate quality: model) reads it; DRM and the "
            "format class always come first and the location priority, folder fit, "
            "reviewed tags, standard name, the higher measured reach of lossless copies and "
            "the path always last. The whole-album ranking uses the same order with the track "
            "profiles aggregated per album."
        ),
        when_to_change=(
            "Move bitrate before integrity to prefer a higher bit rate over a clean decode, or "
            "drop level to ignore loudness and clipping entirely."
        ),
        safety=_SAFETY,
        example=(
            "Put Integrity ahead of Bit rate when decoder findings should settle the choice "
            "before the rates are compared."
        ),
    ),
    "duplicate_copies_quality_bitrate_band_percent": SettingDetails(
        decides=(
            "At the default 10 %, lossy copies at 245 and 256 kbps tie and the next factor "
            "decides, while 128 against 192 kbps still decides; 0 % ties only identical rates. "
            "The effective rate counts the codec equivalence, the VBR credit and a suspected "
            "transcode's cap, and a copy more than this share below the best one drops out. The "
            "same band ties two albums' mean bit rates."
        ),
        options=(
            level("0 %", "Only identical effective bit rates tie."),
            level("1-50 %", "Rates within the share of the best tie; 10 % ties 245 and 256 kbps."),
        ),
        default=(
            "10 %: encoders' average rates of one setting differ by a few percent, and a 10 % "
            "difference is not audible; a 128 against a 192 kbps copy still decides."
        ),
        interactions=(
            "Detailed model only. Works with VBR preference and credit (Duplicate "
            "quality: VBR preference, Duplicate quality: VBR credit) and Codec "
            "equivalence (Duplicate quality: codec equivalence)."
        ),
        when_to_change=(
            "Lower it to let small bit rate differences decide; raise it to let the encoding and "
            "the level decide more often."
        ),
        safety=_SAFETY,
        example=(
            "With a ten-percent tie band and all adjustments equal, copies at 240 and 250 kbps "
            "move on to the next deciding factor."
        ),
    ),
    "duplicate_copies_quality_vbr_preference": SettingDetails(
        decides=(
            "Whether and how strongly the detailed model prefers a VBR (or ABR) copy over a CBR "
            "copy, in its bit rate and encoding factors."
        ),
        options=(
            choice(
                "comparable",
                "Comparable bit rates",
                (
                    "A VBR copy's average bit rate counts with the VBR credit (Duplicate "
                    "quality: VBR credit) in the bit rate factor, and VBR wins the encoding "
                    "factor: LAME -V 0 at 245 kbps counts as 306 kbps, beats CBR 256 kbps and "
                    "ties CBR 320 kbps, which VBR then wins; -V 2 at 190 kbps (238) still "
                    "loses to CBR 320."
                ),
            ),
            choice(
                "tie_only",
                "Only a bit rate tie",
                "No credit: VBR wins only when the bit rates tie within the bit rate band.",
            ),
            choice("off", "No preference", "VBR and CBR are equal; only the bit rate counts."),
        ),
        default=(
            "Comparable bit rates: VBR is preferred over non-VBR, without letting a much lower "
            "VBR rate beat a much higher CBR one."
        ),
        example=(
            'The Escape Club\'s "Wild, Wild West": a LAME 3.98 --preset 256 ABR file '
            "(253 kbps) and a CBR 192 kbps copy. Comparable counts the ABR file as 316 kbps and "
            "keeps it; so would the bit rate alone."
        ),
        interactions=(
            "Detailed model only; the credit is set by Duplicate quality: VBR credit and "
            "compared within Duplicate quality: bit rate tie band."
        ),
        when_to_change=(
            "Choose tie_only if you trust CBR 320 over any VBR preset, off to compare bit rates "
            "only."
        ),
        safety=_SAFETY,
    ),
    "duplicate_copies_quality_vbr_credit_percent": SettingDetails(
        decides=(
            "How much a VBR or ABR copy's average bit rate is raised for the bit rate comparison "
            "when VBR preference is comparable: VBR spends its bits where the music needs them, "
            "so its average understates its quality against a constant rate."
        ),
        options=(
            level("0 %", "No credit (as tie_only)."),
            level("1-100 %", "The average counts this much more: 25 % makes 245 kbps count 306."),
        ),
        default="25 %: LAME -V 0 (about 245 kbps) then ties CBR 320 kbps, as listening tests find.",
        interactions=(
            "Read only with Duplicate quality: VBR preference comparable and the detailed "
            "model; a suspected transcode's cap applies after it."
        ),
        when_to_change=(
            "Raise it to let -V 2 rival CBR 320; lower it to favour CBR at higher rates."
        ),
        safety=_SAFETY,
        example=(
            "A 25 percent credit makes an eligible 240 kbps variable bit-rate copy count as 300 "
            "kbps for comparison."
        ),
    ),
    "duplicate_copies_quality_codec_equivalence": SettingDetails(
        decides=(
            "In the bit rate factor, a 128 kbps AAC copy counts as about 166 kbps at AAC's "
            "default 130 percent, before the VBR credit and a transcode's cap; MP3 stays the "
            "yardstick at 100."
        ),
        options=(
            level(
                "Per codec",
                "mp3, mp2, aac, vorbis, opus and wma, each a whole percentage of 25-400; codecs "
                "left out keep their default. On the desktop one codec=percent per line.",
            ),
            level(
                "MP3 100",
                "MP3 is the yardstick; lowering it makes every other codec count relatively more.",
            ),
        ),
        default=(
            "mp3 100, mp2 70, aac 130, vorbis 130, opus 160, wma 100: the usual transparency "
            "rates (MP3 about 192, AAC about 128-160, Vorbis about 160, Opus about 128 kbps)."
        ),
        interactions=(
            "Detailed model only, in the bit rate factor; the VBR credit and a transcode's cap "
            "apply on top."
        ),
        when_to_change="Change a codec's figure if your own listening ranks it differently.",
        safety=_SAFETY,
        example=(
            "With AAC set to 130 percent, a 128 kbps AAC copy counts as about 166 kbps before "
            "other adjustments."
        ),
    ),
    "lossy_origin_duplicate_ranking": SettingDetails(
        decides="Whether detailed duplicate ranking can use the Audio origin audit's measurements.",
        options=(
            on("Use the current audit measurement when it supports an audio origin verdict."),
            off("Use the ordinary duplicate quality profiles."),
        ),
        default="Off. Running the audit alone keeps the existing ranking inputs.",
        example=(
            "A lossless file with a sharp cutoff can rank below another lossless copy with a "
            "fuller band. A cutoff never puts it behind a lossy copy."
        ),
        interactions=(
            "Works with the Detailed quality model and the chosen transcode sensitivity. "
            "A file needs a current measurement for this setting to affect its ranking. A file "
            "that BeatNeat itself made from a lossy file always counts as that file."
        ),
        when_to_change="Enable after you have reviewed the library's audio origin findings.",
        safety=(
            "A verdict changes ranking evidence. Removal still needs its proof and confirmation."
        ),
    ),
    "duplicate_copies_transcode_sensitivity": SettingDetails(
        decides=(
            "Whether a file's audio stops early enough to hint at lossy compression. A lossless "
            "file keeps content to about 93 % of its Nyquist frequency (20.5 kHz at 44.1 kHz); a "
            "lossy file to about its encoder's "
            "lowpass at its claimed bit rate (the LAME tag names it; else LAME's defaults, 1 kHz "
            "less for other encoders). A brick-wall cutoff (25 dB or more across a few hundred "
            "hertz, not a recording's gradual roll-off) this far below that counts. A lossy file "
            "then counts only the bit rate its cutoff points to (16 kHz: 128 kbps). A lossless "
            "file stays lossless, because an old recording can end there as well as a converted "
            "MP3. It loses only to a lossless copy that reaches more than 1 kHz higher "
            "(authenticity). If it would replace a copy that doesn't end there too, you choose "
            "which stays."
        ),
        options=(
            choice("off", "Off", "Cutoffs are measured and shown but never decide."),
            choice("conservative", "Conservative (3 kHz)", "Only cutoffs 3 kHz or more below."),
            choice("balanced", "Balanced (2 kHz)", "Cutoffs 2 kHz or more below the expectation."),
            choice(
                "aggressive",
                "Aggressive (1 kHz)",
                "Cutoffs 1 kHz or more below: also flags lossless files cut at 19 kHz (a 256 kbps "
                "source, or a mastering filter).",
            ),
        ),
        default=(
            "Balanced: in a calibration sample of 51 real files it flagged a "
            "192 kbps MP3 cut at 12.8 kHz and a LAME -V 1 file cut at 16.6 kHz, and none of the "
            "nine FLACs, whose sharpest cutoffs (a mastering filter at 20.4-21.1 kHz) stay "
            "within 2 kHz."
        ),
        example=(
            "Two FLACs of a song: one with content to 22 kHz, one cut sharply at 16 kHz. Any "
            'sensitivity but off keeps the first and says of the second "ends at about 16 kHz '
            '(an old recording or a converted MP3)".'
        ),
        interactions=(
            "Needs decoded profiles; "
            "detailed model only. The authenticity and bitrate factors read it."
        ),
        when_to_change=(
            "Choose conservative if genuine old recordings are flagged, aggressive to catch "
            "high-rate transcodes."
        ),
        safety=_SAFETY,
    ),
    "duplicate_copies_quality_clipping_per_minute": SettingDetails(
        decides=(
            "A clipped run is three or more identical samples at the waveform's extreme, a lossy "
            "decode's clamped overs included; at the default 50 a minute, loud masters measuring "
            "10-40 pass and only brick-walled ones count. An unclipped copy beats a clipped one "
            "when the factors before tie."
        ),
        options=(
            level("0.5-49", "Stricter: loud but unclipped masters start to count as clipped."),
            level("50-10,000", "Laxer: only brick-walled masters count; 50 is the default."),
        ),
        default=(
            "50 runs a minute: in a calibration sample, unclipped masters measured 0-1, loud ones "
            "10-40 (a lossy decoder's overs) and brick-walled ones 330 and 680, so 50 counts only "
            "brick-walled masters."
        ),
        interactions=(
            "Detailed model, level factor (after the bit rate and encoding by default); the "
            "dynamic range margin decides next. Needs decoded profiles."
        ),
        when_to_change="Lower it to prefer the quieter master more often.",
        safety=_SAFETY,
        example=(
            "At 50 clipped runs per minute, a copy measured at 60 runs meets the clipping "
            "threshold."
        ),
    ),
    "duplicate_copies_quality_quiet_margin_lu": SettingDetails(
        decides=(
            "At the default 10 LU, a copy whose EBU R128 integrated loudness is -26 LUFS in a "
            "group with a -14 median is a bad rip, while masters of one song, differing by up to "
            "about 8 LU, are not. Such a copy loses the level factor; smaller loudness "
            "differences never decide."
        ),
        options=(
            level("1-9 LU", "Stricter: ordinary mastering differences start to count."),
            level("10-40 LU", "Only rips far quieter than the others; 10 is the default."),
        ),
        default=(
            "10 LU: masters of one song differ by up to about 8 LU (a 1980s CD against a 2000s "
            "remaster), a rip at the wrong gain by far more."
        ),
        interactions="Detailed model, level factor; needs decoded profiles of every copy.",
        when_to_change="Raise it if remasters are treated as bad rips.",
        safety=_SAFETY,
        example=(
            "If the group median is -14 LUFS, a copy at -26 LUFS falls below a ten-unit margin "
            "and can lose on loudness."
        ),
    ),
    "duplicate_copies_quality_dr_margin_db": SettingDetails(
        decides=(
            "How far apart two copies' dynamic range (the TT / foobar2000 DR meter: 3-second "
            "blocks, the loudest 20 %, the second-highest peak) must be before the more dynamic "
            "(less brick-walled) master wins the level factor."
        ),
        options=(
            level(
                "0.5-2.9 dB", "Small differences decide (two encodes of one master differ by 0.5)."
            ),
            level("3-20 dB", "Only different masters differ this much; 3 is the default."),
        ),
        default=(
            "3 dB: two encodes of one master measure within about 1 dB; a remaster against the "
            "original often 4-8 dB."
        ),
        interactions="Detailed model, level factor, after the quiet-rip and clipping steps.",
        when_to_change="Lower it to prefer the more dynamic master more often.",
        safety=_SAFETY,
        example="At a three-decibel threshold, a two-decibel gap goes on to the next ranking step.",
    ),
    "duplicate_copies_analysis_enabled": SettingDetails(
        decides=(
            "Whether audio-quality analysis decode files with ffmpeg (ffmpeg executable) "
            "for the decoded measurements, or read only their headers."
        ),
        options=(
            on(
                "Header facts and decoded measurements (cutoff, clipping, loudness, "
                "dynamic range, dropouts, decoder errors, the FLAC MD5). A file without "
                "ffmpeg keeps its header facts (decoder unavailable)."
            ),
            off(
                "Header facts only: VBR or CBR, encoder and preset, bit depth, DRM. The detailed "
                "model's decoded steps are then skipped."
            ),
        ),
        default=(
            "On: the decoded measurements are what tell a transcode, a clipped master or a "
            "damaged copy."
        ),
        interactions=(
            "Uses ffmpeg executable; the seconds analysed and workers set the cost; Audio "
            "analysis: in previews decides what a preview reads."
        ),
        when_to_change="Turn it off on a machine without ffmpeg or to analyse headers quickly.",
        safety=_ANALYSIS_SAFETY,
        example=(
            "With decoding on, Analyse the audio can measure decoder errors and loudness as "
            "well as reading the file header."
        ),
    ),
    "duplicate_copies_analysis_seconds": SettingDetails(
        decides=(
            "At 0 a FLAC's MD5 is checked and dropouts are found anywhere, about 2 seconds a "
            "track; at 60, about 1 second, and the tail window still finds missing audio at the "
            "end. Above 0, the three windows lie at the file's start, middle and end and together "
            "last this many seconds."
        ),
        options=(
            level(
                "0 (the whole file)",
                "Every measurement over the whole track; a FLAC's MD5 is checked and dropouts are "
                "found anywhere. About 2 seconds a file in calibration.",
            ),
            level(
                "1-1,800 seconds",
                "Three windows: about 1 second a file at 60. The tail window still finds missing "
                "audio at the end; the cutoff is read from every window's spectrum.",
            ),
        ),
        default="0: the whole file, the most reliable measurements for a one-time cached run.",
        interactions=(
            "Read by the analysis operations and a preview's own decodes; part of the analysis "
            "settings bound into a removal's confirmation."
        ),
        when_to_change="Set 60-90 to analyse a large library faster.",
        safety=_ANALYSIS_SAFETY,
        example=(
            "A 30-second sample checks three windows near the start, midpoint and end of a long "
            "track."
        ),
    ),
    "duplicate_copies_analysis_workers": SettingDetails(
        decides=(
            "How many files audio-quality analysis analyse at once, each in a worker "
            "process of its own (the measurements are pure Python: threads would share "
            "one core)."
        ),
        options=(
            level(
                "1", "One file at a time, in the server's own process (about 0.5 files a second)."
            ),
            level(
                "2 to 32",
                "That many worker processes, each with an ffmpeg decode. A full decode takes "
                "about five seconds per file per worker. Storage and CPU load affect the rate.",
            ),
        ),
        default=(
            "3, as the fingerprint run: about 1.2 files a second (4,000 an hour) while leaving the "
            "machine and the share room for the server's other work."
        ),
        interactions=(
            "Each chunk of 64 files is admitted to the research lane; a cancel stops between files "
            "(a file a worker has started finishes first)."
        ),
        when_to_change=(
            "Raise it for an overnight run on an idle machine with enough cores. Lower it if "
            "the share or the machine is busy."
        ),
        safety=_ANALYSIS_SAFETY,
        example=(
            "With three workers, audio analysis can decode up to three files at once on this "
            "computer."
        ),
    ),
    "duplicate_copies_analysis_on_preview": SettingDetails(
        decides=(
            "What a duplicates audit, removal preview or planned batch does for a copy without a "
            "cached profile (the cache is filled only by the analysis operations)."
        ),
        options=(
            choice("off", "Cached profiles only", "The inventory's facts and cached profiles."),
            choice(
                "headers",
                "Read headers",
                "Also reads the copy's header now (a few kilobytes: VBR, encoder, DRM), kept in "
                "memory for the execute.",
            ),
            choice(
                "decode",
                "Decode a few",
                (
                    "Also decodes up to Audio analysis: decodes per preview copies per call "
                    "in memory, then reads headers."
                ),
            ),
        ),
        default=(
            "Read headers: VBR and the encoder decide often, and a header costs about 40 ms over "
            "the share (a cluster's copies are read 8 at once)."
        ),
        interactions=(
            "Detailed model only. Nothing a preview reads is stored; the execute plans again with "
            "the same reads (kept in the server's memory)."
        ),
        when_to_change=(
            "Choose decode for a small preview before the analysis has run; cached "
            "profiles only for a planned run over tens of thousands of unanalysed files "
            "(their header reads add minutes), or run the audio analysis for files "
            "without profiles first."
        ),
        safety=_ANALYSIS_SAFETY,
        example=(
            "Choose Read headers if a duplicate preview should get basic facts without waiting "
            "for a decode."
        ),
    ),
    "duplicate_copies_analysis_preview_max_files": SettingDetails(
        decides=(
            "When previews decode, each copy takes about two seconds, so the default 32 decodes a "
            "preview of a few groups in about a minute; an audit finding 40 uncached copies "
            "decodes up to 32."
        ),
        options=(
            level("1-31", "Fewer decodes: faster previews."),
            level("32-1,024", "More copies decoded per call (about 2 seconds each)."),
        ),
        default="32: a preview of a few groups decodes them all in about a minute.",
        interactions="Read only with Decode a few in Audio analysis: in previews.",
        when_to_change="Raise it for a one-off preview of many unanalysed groups.",
        safety=_ANALYSIS_SAFETY,
        example=(
            "With a limit of 32, an audit that finds 40 uncached copies can decode up to 32 for "
            "its preview."
        ),
    ),
    "duplicate_copies_analysis_skip_folders": SettingDetails(
        decides=(
            "The folders whose files the audio analysis for files without profiles leaves "
            'out: a folder name ("Audio Books", matched as any folder of a path, ignoring '
            "case) or a folder path."
        ),
        options=(
            level("Empty", "Every file of the scope is analysed."),
            level("Names or paths", "Up to 64, one per line."),
        ),
        default="Empty: the default scope (the duplicates audit's look-alikes) is already narrow.",
        interactions=(
            "A call's skip-folder list overrides it; the duplicates audit itself is unaffected."
        ),
        when_to_change="Add Audio Books or podcasts you never deduplicate.",
        safety=_ANALYSIS_SAFETY,
        example=(
            "Add Spoken Word as a folder name to leave audio below folders of that name out of "
            "the missing-analysis job."
        ),
    ),
    # A finding repaired losslessly never keeps a clearly worse copy.
    "duplicate_copies_repairable_defects": SettingDetails(
        decides=(
            "How a copy whose only integrity findings BeatNeat repairs losslessly (a "
            "cut-short last MP3 frame, a header that gives a wrong playing time) ranks "
            "against the copies of its format class that have no finding. Read by every "
            "duplicates decision: the duplicate comparison, the duplicate removal preview "
            "and confirmation, the planned batches and `library.duplicates.reaudit.*`, on "
            "every interface."
        ),
        options=(
            choice(
                "repair_better_copy",
                "Repair the better copy",
                "A copy with only a repairable finding counts as it will be once repaired "
                "(passing) when it is clearly better than every copy without a finding: at "
                "least Duplicate quality: repair bit-rate gap steps of the MP3 bit-rate ladder "
                "above them, or free of the transcode signs they all show (Duplicate quality: "
                "repair over transcodes). It is then kept, and its repair is part of the "
                "removal (Duplicate quality: repair kept copies). When it is not clearly "
                "better, the copy without a finding wins; when every quality factor ties, the "
                "copy that needs no repair wins.",
            ),
            choice(
                "prefer_no_repair",
                "Prefer a copy that needs no repair",
                "A repairable finding ranks below a clean copy at the first step, whatever the "
                "bit rate: a 192 kbps copy with a cut-short last frame is removed for a clean "
                "128 kbps one. The earlier ranking.",
            ),
        ),
        default=(
            "Repair the better copy: the repair is lossless (the cut-short last frame is "
            "undecodable anyway, and a header rewrite touches no audio), so a repairable finding "
            "is never a reason to keep a clearly worse copy. Lossless always comes before lossy."
        ),
        example=(
            "Two copies of Greenfields: a 192 kbps MP3 whose last frame is cut short and a clean "
            "128 kbps MP3. The bit rates are 2 steps apart (128, 160, 192), so the 192 kbps copy "
            "counts as repaired and is kept; the removal trims its last frame and the 128 kbps "
            "copy goes to the recovery folder. With Prefer a copy that needs no repair the 128 "
            "kbps copy is kept."
        ),
        interactions=(
            "Read with Duplicate quality: repair bit-rate gap, Duplicate quality: repair "
            "over transcodes and Duplicate quality: repair kept copies. Both quality "
            "models (Duplicate quality: model) apply it; the format-class rule and Retain "
            "full albums still decide first. The value is bound into every removal's "
            "confirmation."
        ),
        when_to_change=(
            "Choose Prefer a copy that needs no repair only if you never want a file changed by "
            "a repair, for example on a read-only archive."
        ),
        safety=_SAFETY,
    ),
    "duplicate_copies_repair_bitrate_steps": SettingDetails(
        decides=(
            "At the default of one step, a copy with a repairable finding is kept and repaired "
            "when its rate beats the best clean copy's by a ladder class, such as 160 against 128 "
            "kbps. The rates are the MP3-equivalent ones the bit rate factor compares (the codec "
            "equivalence and the VBR credit count: AAC 128 kbps is about MP3 166), and the gap "
            "must also lie outside the bit rate tie band."
        ),
        options=(
            level(
                "0 (Always)",
                "A repairable finding never decides on its own; it only breaks a tie after every "
                "quality factor.",
            ),
            level(
                "1-6 steps",
                "1: 128 against 160 kbps or more; 2: 128 against 192 kbps or more; 3: 128 against "
                "224 kbps.",
            ),
        ),
        default=(
            "1 step: any higher class of the ladder is clearly better audio, and the repair "
            "costs nothing in sound; within one class the copy without a finding is kept."
        ),
        interactions=(
            "Read only under Repair the better copy; "
            "the rates come from Duplicate quality: codec equivalence, Duplicate quality: "
            "VBR credit and Duplicate quality: bit rate tie band."
        ),
        when_to_change=(
            "Raise it to 2 to repair only for a large gap (128 against 192 kbps); set 0 to let "
            "the measured quality decide alone."
        ),
        safety=_SAFETY,
        example=(
            "On the MP3 ladder, 256 kbps is one step above 224 kbps. A repairable copy at 256 "
            "can meet a one-step requirement."
        ),
    ),
    "duplicate_copies_repair_over_transcode": SettingDetails(
        decides=(
            "When on, a genuine copy with a repairable finding is kept and its repair planned "
            "whenever every clean copy shows a brick-wall cutoff far below what its format or bit "
            "rate keeps, such as an upconverted MP3 or a FLAC made from an MP3."
        ),
        options=(
            on("The genuine copy counts as repaired and is kept; its repair is planned."),
            off("Only the bit-rate gap lets a repairable copy win."),
        ),
        default="On: a transcode can never sound better than its source.",
        interactions=(
            "Needs decoded profiles of every compared copy (the audio analysis for files "
            "without profiles) and Duplicate quality: transcode sensitivity not off; read "
            "only under Repair the better copy."
        ),
        when_to_change="Turn it off if the transcode detection flags genuine old recordings.",
        safety=_SAFETY,
        example=(
            "If a higher-quality copy has only a repairable header, it can win when every clean "
            "copy has measured transcode signs."
        ),
    ),
    "duplicate_copies_repair_kept_copies": SettingDetails(
        decides=(
            "Whether a copy kept with a repairable finding is repaired as part of the "
            "duplicates removal (the confirmed duplicate removal, the planned batches) "
            "and of the re-audit's swap (the confirmed re-audit of past removals), after "
            "the other copies are removed and before Plex reads the kept copy."
        ),
        options=(
            choice(
                "repair",
                "Repair it with the removal",
                "The existing repairs run on the kept copy, each previewed and confirmed on its "
                "own: Repair truncated frames trims the cut-short last frame (verified backup "
                "copy, receipt) and Repair duration header rewrites the header (staged, "
                "verified, journaled). The result lists each repair.",
            ),
            choice(
                "leave",
                "Leave it for the next write",
                (
                    "The kept copy stays as it is; the next write of the file repairs it "
                    "(Truncated final MP3 frame, Wrong duration header)."
                ),
            ),
        ),
        default=(
            "Repair it with the removal: the better copy is kept because it will be repaired, "
            "so the repair belongs to the same step."
        ),
        interactions=(
            "Uses the recovery folder like every repair. With database-history backups a "
            "trimmed frame cannot be undone (it holds no audio). Plex is synchronized after the "
            "repair."
        ),
        when_to_change="Choose Leave if files may change only through Review.",
        safety=(
            "Only the existing repairs write, each with its own preview, confirmation, verified "
            "backup and journal; a refused repair leaves the kept copy as it was and is reported."
        ),
        example=(
            "Choose Repair it with the removal to fix an eligible kept copy's length header as "
            "part of the same cleanup workflow."
        ),
    ),
}

__all__ = ["DETAILS"]
