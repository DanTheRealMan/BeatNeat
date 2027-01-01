"""The Sound workshop's engine: read a song, work on it, encode it once and prove the new file.

:class:`FfmpegSoundEngine` does with ffmpeg what :class:`beatneat.domain.sound_plan.SoundEngine`
promises. One run of ffmpeg reads the song, does every step in 64 bits and sends the same samples
to the encoder and to BeatNeat. Then the finished file is decoded to its end: a lossless one must
hold exactly those samples, a lossy one must have their length, sound like them from beginning to
end and be the same recording. A file that can't be proven is refused.

A song that fails a checksum of its own is refused by name before anything else: a new file would
hold its wrong sound exactly, and nothing later could tell.

The engine reads the files it is given and writes only the stage. A song that was cut or whose
tone was changed is compared by a small copy in the temporary folder, which is removed at once.
"""

from __future__ import annotations

import math
import re
import tempfile
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Lock
from typing import Final

from beatneat.audio.decoded_audio import (
    DecodedAudio,
    DecodeUnavailableError,
    decode_pcm_command,
    decode_timeout,
)
from beatneat.audio.ffmpeg_abilities import abilities, with_exact_clock
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintDecodeError,
    FingerprintGenerationError,
)
from beatneat.audio.format_conversion_codec import (
    BIT_EXACT,
    INPUT_OPTIONS,
    conversion_source_audio,
    encoder_options,
    short_song_options,
    steady_song,
)
from beatneat.audio.format_conversion_verification import (
    NO_PROOF,
    ConversionVerificationError,
    NoFingerprintProofError,
    has_length_of,
    loses_its_fingerprint,
    matching_fingerprint_error,
    refuse_too_large,
    require_target_shape,
    run_in_of,
    run_ins,
)
from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    AudioStreamFacts,
    CompletedRun,
    FfmpegCodec,
    LosslessCodecError,
    StreamingRunner,
    check_encoder_space,
    run_streaming,
)
from beatneat.audio.planned_level import refuse_another_level
from beatneat.audio.quality_analysis import read_header
from beatneat.audio.song_sound import SongDamagedError, read_song
from beatneat.audio.sound_filters import (
    SoundGraph,
    any_places,
    filter_graph,
    keeps_every_sample,
    measured_graph,
    ordinary_names,
    places,
    resampled,
    song_itself,
    songs_around,
    source_graph,
    usual_names,
    whole_file,
)
from beatneat.audio.sound_likeness import SoundLevelError, SoundPicks, refuse_another_sound
from beatneat.audio.speaker_layouts import speakers
from beatneat.audio.wavpack_media import wavpack_is_hybrid
from beatneat.domain.format_conversion import ConversionPlanningError
from beatneat.domain.sound_chain import StepKind
from beatneat.domain.sound_plan import (
    ALONE,
    LOST_MIX,
    NO_NAMES,
    Cancelled,
    Context,
    Rendered,
    SampleRange,
    SongPlan,
    SoundAbilities,
    SoundCancelled,
    SoundEngineError,
    SoundMeasure,
    SoundProof,
    SourceSound,
    lost_in_mix,
    resampled_length,
)

GLOBAL_OPTIONS: Final = INPUT_OPTIONS[: -len(LOCAL_AUDIO_INPUT_OPTIONS)]
_SPARE_SECONDS: Final = 120.0
# A meter reading covers the last 0.4 seconds and comes every 0.1 seconds.
_FIRST_FULL_READING: Final = 4
_QUIETEST_READING: Final = -70_000
_FRAME: Final = re.compile(rb"frame:([0-9]{1,10})\s+pts:.*")
_MOMENTARY: Final = b"lavfi.r128.M"
_SHORT: Final = b"lavfi.r128.S"
_RMS_LEVEL: Final = b"lavfi.astats.Overall.RMS_level"
_PEAK_LEVEL: Final = b"lavfi.astats.Overall.Peak_level"
# Silence on both sides lets the interpolator see the edges of the song.
_SILENCE_SECONDS: Final = 0.2
# Where the tops of the waves were cut off, the peak was higher than the highest number there is.
_CUT_OFF: Final = 1.01
# So far above the limit a song may go before the look at its level loses the tops of its waves.
_QUIETER_DB: Final = 12.0
_REMEMBERED: Final = 1_024
# A copy for fpcalc. Said in the graph: given to the output, an older ffmpeg changes the sample rate
# somewhere in the middle, and the steps after it count other samples.
_SMALL: Final = "aresample=11025,aformat=sample_fmts=s16:channel_layouts=mono[small]"
_AS_WAV: Final = ("-c:a", "pcm_s16le", "-f", "wav")
# These hold checksums of their own sound.
_CHECKED: Final = frozenset({".flac", ".wv"})
_ERRORS: Final = (
    ConversionPlanningError,
    ConversionVerificationError,
    DecodeUnavailableError,
    FingerprintGenerationError,
    LosslessCodecError,
    OSError,
    SongDamagedError,
)


class FfmpegSoundEngine:
    """The engine on the ffmpeg and the Chromaprint that BeatNeat already uses."""

    def __init__(
        self,
        *,
        codec: FfmpegCodec,
        fingerprints: ChromaprintAdapter,
        runner: StreamingRunner = run_streaming,
    ) -> None:
        self._codec = codec
        self._fingerprints = fingerprints
        self._runner = runner
        # To look for ffmpeg in every folder of the PATH takes longer than to start it.
        self._found: Path | None = None
        self._lock = Lock()
        self._lengths: OrderedDict[tuple[str, int, int], int] = OrderedDict()

    def abilities(self) -> SoundAbilities:
        """What this ffmpeg can do. The first call runs it a few times for that."""

        with in_plain_words():
            return abilities(self._ffmpeg(), runner=self._runner)

    def look(self, source: Path) -> SourceSound:
        with in_plain_words():
            require_absolute(source)
            facts = self._codec.probe(source, local_audio_only=True)
            whole = not wavpack_is_hybrid(source) if facts.codec_name == "wavpack" else None
            audio = conversion_source_audio(facts, wavpack_lossless=whole)
            samples = self._length(source, audio.channels, audio.sample_rate_hz, facts=facts)
            seconds = samples / audio.sample_rate_hz
            bitrate = None if audio.lossless else _bitrate_kbps(source, seconds)
            return SourceSound(facts.codec_name, audio, samples, bitrate)

    def measure(
        self,
        source: Path,
        plan: SongPlan | None = None,
        *,
        context: Context = ALONE,
        finished: bool = False,
        is_cancelled: Cancelled | None = None,
    ) -> SoundMeasure:
        with in_plain_words(is_cancelled):
            require_absolute(source)
            if plan is None:
                facts = self._codec.probe(source, local_audio_only=True)
                channels = facts.channels
                samples = self._length(
                    source, channels, facts.sample_rate, is_cancelled, facts=facts
                )
                graph = whole_file(source, samples, facts.sample_rate, codec=facts.codec_name)
            else:
                channels = plan.source.audio.channels
                can = self._able(plan)
                self._refuse_other_songs(source, plan, context, is_cancelled)
                build = filter_graph if finished else measured_graph
                graph = build(source, plan, resampler=can.resampler, context=context)
            with self._steady(graph, channels, is_cancelled) as graph:
                return self._measured(
                    graph, channels if plan is None else plan.audio.channels, is_cancelled
                )

    def render(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        *,
        context: Context = ALONE,
        excerpt: SampleRange | None = None,
        is_cancelled: Cancelled | None = None,
    ) -> Rendered:
        with in_plain_words(is_cancelled):
            require_absolute(source)
            require_absolute(stage)
            can = self._able(plan)
            if plan.audio.target not in can.targets:
                raise SoundEngineError("This FFmpeg can't write the chosen format.")
            self._refuse_other_songs(source, plan, context, is_cancelled)
            graph = filter_graph(
                source, plan, resampler=can.resampler, context=context, excerpt=excerpt
            )
            refuse_too_large(plan.audio, graph.samples)
            noted = None
            if not keeps_every_sample(plan):
                seconds = graph.samples / graph.sample_rate_hz
                lossy = not plan.audio.target.lossless
                noted = SoundPicks(plan.audio.channels, graph.sample_rate_hz, seconds, close=lossy)
                noted.has_neighbours = context != ALONE or excerpt is not None
            with self._steady(graph, plan.source.audio.channels, is_cancelled) as graph:
                sent = self._encoded(graph, stage, plan, noted, is_cancelled)
            if sent.sample_frames != graph.samples:
                raise SoundEngineError(
                    "The song gave another number of samples than when it was checked."
                )
            changed_rate = plan.audio.sample_rate_hz != plan.source.audio.sample_rate_hz
            return Rendered(
                sent.sample_frames,
                graph.sample_rate_hz,
                sent.sha256,
                can.resampler if changed_rate else None,
                graph.dithered,
                noted,
            )

    def prove(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        rendered: Rendered,
        *,
        excerpt: SampleRange | None = None,
        is_cancelled: Cancelled | None = None,
    ) -> SoundProof:
        with in_plain_words(is_cancelled):
            require_absolute(source)
            require_absolute(stage)
            audio = plan.audio
            facts = self._codec.probe(stage, local_audio_only=True)
            require_target_shape(audio, facts)
            rate = audio.decoded_sample_rate_hz
            same, sent = keeps_every_sample(plan), rendered.noted
            heard: dict[int, SoundPicks] = {}

            def played(chunk: bytes) -> None:
                for picks in heard.values():
                    picks.feed(chunk)

            if not same and not isinstance(sent, SoundPicks):
                raise SoundEngineError("A new file has to be proven right after it is made.")
            if isinstance(sent, SoundPicks) and not audio.target.lossless:
                times = rate // rendered.sample_rate_hz
                heard = {lead: sent.of_the_new_file(times, run_in=lead) for lead in run_ins(audio)}
            found = self._audible(
                stage,
                facts,
                is_cancelled,
                played if heard else None,
            )
            self._refuse_other_samples(plan, rendered, found, facts.duration_seconds)
            same_sound = audio.target.lossless
            if isinstance(sent, SoundPicks) and heard:
                expected = resampled_length(rendered.samples, rendered.sample_rate_hz, rate)
                same_sound = refuse_another_sound(
                    audio,
                    sent,
                    heard[run_in_of(audio, expected, found.sample_frames)],
                    speakers(facts.channel_layout, audio.channels),
                    places(plan),
                )
            # The meter takes the longest. The song is read again in the meantime.
            with ThreadPoolExecutor(1) as beside:
                level = None
                if isinstance(sent, SoundPicks):
                    level = beside.submit(self._cut_off, source, plan, excerpt, sent, is_cancelled)
                measured = self._measured(
                    whole_file(stage, found.sample_frames, rate, codec=facts.codec_name),
                    audio.channels,
                    is_cancelled,
                )
                if level is not None:
                    clipped, original = level.result()
                    if clipped:
                        measured = replace(measured, true_peak=max(measured.true_peak, _CUT_OFF))
                    if original is not None:
                        power = measured.mean_square
                        if power is None or lost_in_mix(original, power):
                            raise SoundEngineError(LOST_MIX)
            if same:
                song = song_itself(source, plan, excerpt, rendered.sample_rate_hz)
                kept = self._decoded(song, audio.channels, is_cancelled)
                if (kept.sample_frames, kept.sha256) != (found.sample_frames, found.sha256):
                    raise SoundEngineError("The new file doesn't hold the song's own samples.")
                return SoundProof("identical_pcm", found.sample_frames, found.sha256, measured)
            alike = self._named_plainly(stage, facts, found, is_cancelled)
            difference = self._recording_difference(
                source, alike, plan, excerpt, same_sound, is_cancelled
            )
            return SoundProof(
                (
                    "identical_transformed_pcm"
                    if audio.target.lossless
                    else "duration_and_fingerprint"
                ),
                found.sample_frames,
                found.sha256,
                measured,
                difference,
            )

    def recheck(
        self, stage: Path, proof: SoundProof, *, is_cancelled: Cancelled | None = None
    ) -> None:
        with in_plain_words(is_cancelled):
            require_absolute(stage)
            facts = self._codec.probe(stage, local_audio_only=True)
            found = self._audible(stage, facts, is_cancelled, proven=proof.samples)
            if (found.sample_frames, found.sha256) != (proof.samples, proof.output_pcm_sha256):
                raise SoundEngineError("The tags changed the sound of the new file.")

    def _able(self, plan: SongPlan) -> SoundAbilities:
        """Refuse a song with a step this ffmpeg can't do."""

        can = self.abilities()
        if not {step.step for step in plan.steps} <= can.steps:
            raise SoundEngineError("This FFmpeg can't do one of the chosen steps.")
        if can.needs_names(plan.steps, plan.audio.channels, places(plan)):
            raise SoundEngineError(NO_NAMES)
        return can

    def _refuse_other_songs(
        self, source: Path, plan: SongPlan, context: Context, is_cancelled: Cancelled | None
    ) -> None:
        """Refuse a song of another length than planned, and neighbours that don't fit to it.

        The filters fill up what is missing with silence, so nothing would show it later."""

        audio = plan.source.audio
        if self._length(source, audio.channels, audio.sample_rate_hz, is_cancelled) != (
            plan.source.samples
        ):
            raise SoundEngineError("The song has another length than when it was checked.")
        for song in songs_around(plan, context):
            require_absolute(song.path)
            facts = self._codec.probe(song.path, local_audio_only=True)
            if (facts.sample_rate, facts.channels) != (audio.sample_rate_hz, audio.channels):
                raise SoundEngineError(
                    "The song before or after has another sample rate or other channels, so the "
                    "two can't go on without a gap."
                )
            try:
                samples = self._length(
                    song.path, facts.channels, facts.sample_rate, is_cancelled, facts=facts
                )
            except SongDamagedError as damage:
                raise SoundEngineError(f"The song before or after is damaged. {damage}") from damage
            if song.keep.end > samples:
                raise SoundEngineError("The song before or after is shorter than planned.")

    # -- the runs of ffmpeg --------------------------------------------------------------------

    def _ffmpeg(self) -> str:
        if self._found is not None and self._found.is_file():
            return str(self._found)
        found = self._codec.availability()
        if not found.available or found.ffmpeg is None:
            raise SoundEngineError("Choose working FFmpeg and FFprobe executables in Settings.")
        self._found = Path(found.ffmpeg)
        return found.ffmpeg

    def _length(
        self,
        path: Path,
        channels: int,
        rate: int,
        is_cancelled: Cancelled | None = None,
        *,
        facts: AudioStreamFacts | None = None,
    ) -> int:
        """The decoded length of a song, counted once as long as the file stays as it is.

        Every song is read here before anything is made of it, so a damaged one goes no further."""

        found = path.stat()
        key = (str(path), found.st_size, found.st_mtime_ns)
        with self._lock:
            if key in self._lengths:
                return self._lengths[key]
        if path.suffix.casefold() in _CHECKED:
            song = read_song(
                path,
                ffmpeg=self._ffmpeg(),
                channels=channels,
                sample_rate=rate,
                runner=self._runner,
                is_cancelled=is_cancelled,
            )
            samples = _read_whole(song, channels).sample_frames
        else:
            facts = facts or self._codec.probe(path, local_audio_only=True)
            raw = self._decoded(whole_file(path, 0, rate), channels, is_cancelled)
            samples = _playing_length(raw.sample_frames, _packet_end(facts))
        with self._lock:
            self._lengths[key] = samples
            while len(self._lengths) > _REMEMBERED:
                self._lengths.popitem(last=False)
        return samples

    def _audible(
        self,
        path: Path,
        facts: AudioStreamFacts,
        is_cancelled: Cancelled | None,
        listener: Callable[[bytes], None] | None = None,
        *,
        proven: int | None = None,
    ) -> DecodedAudio:
        """Read every packet, but exclude final packet padding from the sound and its digest.

        Only trust a containing format with a clock, never a duration guessed for raw AAC.
        An excess larger than a final packet isn't padding.

        ``proven``: how many samples the sound had before its tags came. With chapters that go on
        behind the sound, the file can say that length to the millisecond only.
        """
        rate, channels = facts.sample_rate, facts.channels
        end = _packet_end(facts)
        if end is not None:
            if proven is not None and abs(end - proven) * 1000 <= rate:
                end = proven
            raw = self._decoded(whole_file(path, 0, rate), channels, is_cancelled)
            end = _playing_length(raw.sample_frames, end)
            if raw.sample_frames == end and listener is None:
                return raw
        graph = whole_file(path, end or 0, rate, codec=facts.codec_name)
        return self._decoded(graph, channels, is_cancelled, listener)

    def _decoded(
        self,
        graph: SoundGraph,
        channels: int,
        is_cancelled: Cancelled | None,
        listener: Callable[[bytes], None] | None = None,
    ) -> DecodedAudio:
        """What comes out of a graph, as whole numbers of 32 bits. Any complaint refuses it."""

        command = [*self._reading(graph), "-c:a", "pcm_s32le", "-f", "s32le", "pipe:1"]
        return self._pcm(command, graph, channels, is_cancelled, listener=listener)

    def _pcm(
        self,
        command: list[str],
        graph: SoundGraph,
        channels: int,
        is_cancelled: Cancelled | None,
        *,
        widened: bool = False,
        listener: Callable[[bytes], None] | None = None,
    ) -> DecodedAudio:
        found = decode_pcm_command(
            command,
            timeout=time_limit(graph),
            sample_format="s24le" if widened else "s32le",
            channels=channels,
            sample_rate=graph.sample_rate_hz,
            runner=self._runner,
            is_cancelled=is_cancelled,
            widened=widened,
            listener=listener,
            needs_md5=False,
        )
        check_encoder_space(found.returncode, "\n".join(found.error_sample))
        return _read_whole(found, channels)

    def _reading(self, graph: SoundGraph, then: str = "", out: str = "[out]") -> list[str]:
        """The command up to its first output. ``then`` goes on after the graph's ``[out]``."""

        command = [self._ffmpeg(), *GLOBAL_OPTIONS]
        for piece in graph.pieces:
            command += [*LOCAL_AUDIO_INPUT_OPTIONS, "-i", str(piece.path)]
        text = f"{graph.text};[out]{then}" if then else graph.text
        return [*command, "-filter_complex_threads", "1", "-filter_complex", text, "-map", out]

    @contextmanager
    def _steady(
        self, graph: SoundGraph, channels: int, is_cancelled: Cancelled | None
    ) -> Iterator[SoundGraph]:
        """The graph with files that FFmpeg reads evenly from beginning to end."""

        with ExitStack() as files:
            read: dict[Path, Path] = {}
            for path in dict.fromkeys(piece.path for piece in graph.pieces):
                song = steady_song(
                    path,
                    channels,
                    ffmpeg=self._ffmpeg(),
                    runner=self._runner,
                    is_cancelled=is_cancelled,
                )
                read[path] = files.enter_context(song)
            pieces = tuple(replace(piece, path=read[piece.path]) for piece in graph.pieces)
            yield replace(graph, pieces=pieces)

    def _encoded(
        self,
        graph: SoundGraph,
        stage: Path,
        plan: SongPlan,
        noted: SoundPicks | None,
        is_cancelled: Cancelled | None,
    ) -> DecodedAudio:
        """Write the stage, and hash the very samples that went into its encoder."""

        unread = ("-map_metadata", "-1", "-map_chapters", "-1")
        usual = usual_names(plan.audio.target, places(plan))
        both = f"{usual},asplit=2[file][sent]" if usual else "asplit=2[file][sent]"
        command = self._reading(graph, both, "[file]")
        short = short_song_options(plan.audio.target, graph.samples / graph.sample_rate_hz)
        command += [*unread, "-n", *BIT_EXACT, *encoder_options(plan.audio), *short, str(stage)]
        deep = plan.audio.target.lossless and plan.audio.encoded_sample_bits == 24
        form = "s24le" if deep else "s32le"
        command += ["-map", "[sent]", *unread, "-c:a", f"pcm_{form}", "-f", form, "pipe:1"]
        command = with_exact_clock(command[0], command, runner=self._runner)
        return self._pcm(
            command,
            graph,
            plan.audio.channels,
            is_cancelled,
            widened=deep,
            listener=None if noted is None else noted.feed,
        )

    def _measured(
        self, graph: SoundGraph, channels: int, is_cancelled: Cancelled | None
    ) -> SoundMeasure:
        rate = graph.sample_rate_hz
        meter = _Meter(graph.samples * 10 // rate)
        silence = max(2, round(_SILENCE_SECONDS * rate))
        # One decode, two ways. An older ebur128 wants 48 kHz: behind it the peaks would be those of
        # another sound, and without the rate said here the steps would get that sound, too. Apart
        # from it, the silence before the interpolator doesn't shift the loudness windows. Both
        # peak meters accumulate through the last frame.
        fine = resampled(rate * 4, self.abilities().resampler, widest=True)
        stats = "astats=metadata=1:measure_perchannel=none:measure_overall=Peak_level"
        report = r"ametadata=mode=print:file='pipe\:1':direct=1"
        meters = (
            f"aformat=sample_rates={rate},apad=pad_len={silence},asplit=2[loudness][peaks];"
            f"[loudness]ebur128=metadata=1:framelog=verbose,{report}[levels];"
            f"[peaks]{any_places(channels)}asetnsamples=n={math.ceil(rate / 10)}:p=0,"
            f"{stats}+RMS_level,{report},ametadata=mode=delete,"
            f"adelay=delays={silence}S:all=1,{fine},{stats},{report}[metered]"
        )
        run = self._runner(
            [
                *self._reading(graph, meters, "[metered]"),
                *("-f", "null", "-", "-map", "[levels]", "-f", "null", "-"),
            ],
            timeout=time_limit(graph),
            on_stdout=meter.feed,
            is_cancelled=is_cancelled,
        )
        require_clean(run, "FFmpeg could not measure the loudness.")
        meter.finish()
        if meter.peaks <= meter.readings:
            raise SoundEngineError("FFmpeg did not measure the whole song.")
        power = meter.power
        if power is not None and graph.samples:
            power *= (graph.samples + silence) / graph.samples
        return SoundMeasure(
            tuple(sorted(meter.blocks.items())),
            meter.peak,
            meter.range_lu,
            power,
            tuple(sorted(meter.quiet.items())),
        )

    # -- the proof -----------------------------------------------------------------------------

    def _refuse_other_samples(
        self,
        plan: SongPlan,
        rendered: Rendered,
        found: DecodedAudio,
        said_seconds: float | None,
    ) -> None:
        length = rendered.samples, rendered.sample_rate_hz
        if not has_length_of(plan.audio, *length, found.sample_frames, said_seconds):
            raise SoundEngineError("The new file has another length than the song.")
        if plan.audio.target.lossless and found.sha256 != rendered.pcm_sha256:
            raise SoundEngineError("The new file doesn't hold the samples that were written.")

    def _cut_off(
        self,
        source: Path,
        plan: SongPlan,
        excerpt: SampleRange | None,
        sent: SoundPicks,
        is_cancelled: Cancelled | None,
    ) -> tuple[bool, float | None]:
        """Refuse a sound that is louder or quieter than planned, or has a gap.

        Return clipping and, for a downmix, the original power including every channel and
        the final partial window. This also checks the decoded file independently of the picks.
        """

        energy = 0.0
        count = 0
        rest = b""

        def read(quieter_db: float = 0) -> SoundPicks:
            channels = plan.source.audio.channels
            graph = song_itself(source, plan, excerpt, sent.rate_hz, quieter_db=quieter_db)
            seconds = graph.samples / graph.sample_rate_hz
            rumble = plan.does(StepKind.RUMBLE)
            song = SoundPicks(channels, graph.sample_rate_hz, seconds, close=rumble)
            with self._steady(graph, channels, is_cancelled) as graph:

                def collect(chunk: bytes) -> None:
                    nonlocal energy, count, rest
                    song.feed(chunk)
                    if plan.audio.channels < channels and not quieter_db:
                        data = rest + chunk
                        end = len(data) // 4 * 4
                        values = memoryview(data)[:end].cast("i")
                        rest = data[end:]
                        energy += math.sumprod(values, values)
                        count += len(values)

                self._decoded(graph, channels, is_cancelled, collect)
            return song

        song = read()
        try:
            refuse_another_level(plan, song, sent)
        except SoundLevelError:
            # Above the limit the reading loses the tops of the waves, and the plan doesn't: a song
            # can get there without its highest tones, and a lossy one is there already.
            # The limiter works at four times the output rate. Noise can peak well
            # above the loudest original sample even when no sample itself clips.
            fine = plan.does(StepKind.LIMITER) and sent.rate_hz == plan.source.audio.sample_rate_hz
            if not song.at_the_limit and not fine:
                raise
            song = read(_QUIETER_DB)
            peaks = None
            if fine:
                peaks = song.of_the_new_file(4)
                graph = song_itself(source, plan, excerpt, sent.rate_hz * 4, quieter_db=_QUIETER_DB)
                channels = plan.source.audio.channels
                with self._steady(graph, channels, is_cancelled) as graph:
                    heard = self._decoded(graph, channels, is_cancelled, peaks.feed)
                if heard.sample_frames != graph.samples or peaks.windows != song.windows:
                    raise
            refuse_another_level(plan, song, sent, quieter_db=_QUIETER_DB, limiter_peaks=peaks)
        power = energy / count / 2**62 if count else None
        return sent.cut_off and not song.cut_off, power

    def _recording_difference(
        self,
        source: Path,
        new: AbstractContextManager[Path],
        plan: SongPlan,
        excerpt: SampleRange | None,
        same_sound: bool,
        is_cancelled: Cancelled | None,
    ) -> float | None:
        """How far the fingerprints of the song and of the new file are apart.

        Too far refuses the file. ``same_sound``: its samples were compared with the song's, so a
        song that is too short or too even for a fingerprint needs none. A lossless file has its
        proof also on a computer without fpcalc. But when the song has a fingerprint, the new file
        has one."""

        seconds = (excerpt or plan.keep).length / plan.source.audio.sample_rate_hz
        try:
            with self._comparable(source, plan, excerpt, is_cancelled) as song:
                first = self._fingerprints.fingerprint(song, full_track=True).fingerprint
            try:
                with new as stage:
                    second = self._fingerprints.fingerprint(stage, full_track=True).fingerprint
            except FingerprintDecodeError:
                second = None
            if loses_its_fingerprint(first, second):
                raise SoundEngineError(
                    "The song has a fingerprint, and the new file has none that is usable."
                )
            return matching_fingerprint_error(first, second, seconds, seconds)
        except (FingerprintGenerationError, NoFingerprintProofError) as error:
            if plan.audio.target.lossless:
                return None
            if not isinstance(error, FingerprintDecodeError | NoFingerprintProofError):
                raise
            if not same_sound:
                raise SoundEngineError(NO_PROOF) from error
            return None

    @contextmanager
    def _comparable(
        self,
        source: Path,
        plan: SongPlan,
        excerpt: SampleRange | None,
        is_cancelled: Cancelled | None,
    ) -> Iterator[Path]:
        """The song as it should sound: the file itself, or a small copy of the kept part."""

        graph = source_graph(source, plan, excerpt=excerpt)
        names = ordinary_names(places(plan))
        if not names and graph == whole_file(source, plan.source.samples, graph.sample_rate_hz):
            yield source
            return
        with _small_copy() as copy:
            with self._steady(graph, plan.source.audio.channels, is_cancelled) as graph:
                small = ",".join(filter(None, (names, _SMALL)))
                command = self._reading(graph, small, "[small]")
                command += [*_AS_WAV, str(copy)]
                run = self._runner(
                    command,
                    timeout=time_limit(graph),
                    on_stdout=None,
                    is_cancelled=is_cancelled,
                )
            require_clean(run, "FFmpeg could not read the song for the comparison.")
            yield copy

    @contextmanager
    def _named_plainly(
        self,
        stage: Path,
        facts: AudioStreamFacts,
        found: DecodedAudio,
        is_cancelled: Cancelled | None,
    ) -> Iterator[Path]:
        """A new file for fpcalc: the file itself, or a small copy when its one or two channels
        are named as those from the back or the side. What goes into the copy is held against
        ``found``, the samples that were proven."""

        names = ordinary_names(speakers(facts.channel_layout, facts.channels))
        if not names:
            yield stage
            return
        graph = whole_file(stage, found.sample_frames, facts.sample_rate, codec=facts.codec_name)
        with _small_copy() as copy:
            both = f"{names},asplit=2[same][wide];[wide]{_SMALL}"
            command = self._reading(graph, both, "[small]")
            command += [*_AS_WAV, str(copy)]
            command += ["-map", "[same]", "-c:a", "pcm_s32le", "-f", "s32le", "pipe:1"]
            same = self._pcm(command, graph, facts.channels, is_cancelled)
            if (same.sample_frames, same.sha256) != (found.sample_frames, found.sha256):
                raise SoundEngineError("FFmpeg read the new file in two ways.")
            yield copy


@contextmanager
def _small_copy() -> Iterator[Path]:
    """Where a copy for fpcalc goes. It is gone afterwards."""

    with tempfile.TemporaryDirectory(prefix="beatneat-sound-", ignore_cleanup_errors=True) as own:
        yield Path(own) / "part.wav"


def _packet_end(facts: AudioStreamFacts) -> int | None:
    whole, seconds = facts.duration_seconds, facts.stream_seconds or facts.duration_seconds
    if whole and seconds and seconds < whole and _is_rounded(seconds, facts.sample_rate):
        seconds = min(whole, seconds + 0.001)
    formats = (facts.format_name or "").split(",")
    clock = (facts.codec_name == "aac" and "mov" in formats) or (
        facts.codec_name == "vorbis" and "ogg" in formats
    )
    if clock and seconds and math.isfinite(seconds) and seconds > 0:
        return round(seconds * facts.sample_rate)
    return None


def _is_rounded(seconds: float, rate: int) -> bool:
    """Whether a length can be one in whole milliseconds, as an older FFmpeg notes that of the
    sound. It cuts the rest off, so up to a millisecond of the sound is missing."""

    return abs(seconds * 1000 - round(seconds * 1000)) < 1000 / rate


def _playing_length(decoded: int, end: int | None) -> int:
    if end is None:
        return decoded
    if end <= 0 or decoded > end + 1024:
        raise SoundEngineError("The new file has another length than the song.")
    return min(decoded, end)


def _read_whole(found: DecodedAudio, channels: int) -> DecodedAudio:
    if not found.clean or found.byte_count % (4 * channels):
        said = f" FFmpeg says: {found.error_sample[0]}" if found.error_sample else ""
        raise SoundEngineError(f"The song can't be read or written without errors.{said}")
    return found


class _Meter:
    """Reads the meter's lines. ``whole`` readings lie inside the sound; the ones after them
    hold silence and the beginning of the sound, and only their peak counts."""

    def __init__(self, whole: int) -> None:
        self._whole = whole
        self._rest = b""
        self._wrong = False
        self.readings = 0
        self.power: float | None = None
        self.peaks = 0
        self.frame = -1
        self.blocks: Counter[int] = Counter()
        self.quiet: Counter[int] = Counter()
        self.peak = 0.0
        self.range_lu: float | None = None
        self.short: list[float] = []

    def feed(self, chunk: bytes) -> None:
        *lines, self._rest = (self._rest + chunk).split(b"\n")
        for line in lines:
            line = line.strip()
            frame = _FRAME.fullmatch(line)
            if frame is not None:
                self.frame = int(frame[1])
                continue
            key, _, value = line.partition(b"=")
            if key == _MOMENTARY:
                self._wrong |= self.frame != self.readings
                self.readings += 1
            if key in {_MOMENTARY, _SHORT, _PEAK_LEVEL, _RMS_LEVEL}:
                self._read(key, value)

    def _read(self, key: bytes, value: bytes) -> None:
        try:
            number = float(value)
        except ValueError:
            number = math.nan
        if key == _RMS_LEVEL:
            if -math.inf <= number < 1000:
                self.power = 10 ** (number / 10)
            else:
                self._wrong = True
        elif key == _PEAK_LEVEL:
            self.peaks += 1
            if not -math.inf <= number < 1000:
                self._wrong = True
            else:
                self.peak = max(self.peak, 10 ** (number / 20))
        elif not math.isfinite(number):
            # Digital silence reads as "-inf" or "nan" in some versions. It has no loudness.
            self._wrong |= key not in {_MOMENTARY, _SHORT}
        elif key == _MOMENTARY:
            reading = round(number * 1000)
            if _FIRST_FULL_READING <= self.readings <= self._whole:
                if reading >= _QUIETEST_READING:
                    self.blocks[reading] += 1
                elif reading > -120_000:  # exclude the meter's digital silence floor
                    self.quiet[reading] += 1
        elif key == _SHORT and 30 <= self.readings <= self._whole and number > -70:
            self.short.append(number)

    def finish(self) -> None:
        if self._wrong or self._rest or self.readings < self._whole or not self.readings:
            raise SoundEngineError("FFmpeg did not measure the whole song.")
        if self.blocks and self.short:
            # Tech 3342 uses a relative gate 20 LU below the mean energy after the absolute gate.
            mean = math.fsum(10 ** (level / 10) for level in self.short) / len(self.short)
            gate = 10 * math.log10(mean) - 20
            levels = sorted(level for level in self.short if level > gate)
            if len(levels) >= 2:
                self.range_lu = _percentile(levels, 0.95) - _percentile(levels, 0.1)


def _percentile(levels: list[float], fraction: float) -> float:
    position = (len(levels) - 1) * fraction
    left = int(position)
    return levels[left] + (levels[math.ceil(position)] - levels[left]) * (position - left)


@contextmanager
def in_plain_words(is_cancelled: Cancelled | None = None) -> Iterator[None]:
    if is_cancelled is not None and is_cancelled():
        raise SoundCancelled("The work was stopped.")
    try:
        yield
    except _ERRORS as error:
        if is_cancelled is not None and is_cancelled():
            raise SoundCancelled("The work was stopped.") from error
        raise SoundEngineError(str(error)) from error


def require_absolute(path: Path) -> None:
    if not path.is_absolute():
        raise SoundEngineError("A song and its new file need their whole path.")


def require_clean(run: CompletedRun, message: str) -> None:
    if run.cancelled:
        raise SoundCancelled("The work was stopped.")
    if run.timed_out:
        raise SoundEngineError("FFmpeg did not finish within its time limit.")
    if run.returncode or run.stderr:
        raise SoundEngineError(message)


def time_limit(graph: SoundGraph) -> float:
    paths = {piece.path for piece in graph.pieces}
    # The encoder of a long song may take as long as the song on a busy computer.
    song = graph.samples / graph.sample_rate_hz + _SPARE_SECONDS
    return max(song, sum(decode_timeout(path) for path in paths))


def _bitrate_kbps(path: Path, seconds: float) -> int:
    """What the song's header says, or else the size of the file by its length."""

    try:
        said = read_header(path).bitrate_kbps
    except Exception:
        said = None
    return round(said or path.stat().st_size * 8 / seconds / 1000)
