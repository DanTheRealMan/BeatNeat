"""Optional in-memory encodes with the locked speech and analysis extras."""

import io
from collections import Counter
from fractions import Fraction

import pytest

from beatneat.audio.channel_proof import ChannelProof, level_fault
from beatneat.audio.song_level import AAC_ROOM, LOSSLESS_ROOM, LOSSY_ROOM, POOR_ROOM

av = pytest.importorskip("av")
np = pytest.importorskip("numpy")
pytestmark = pytest.mark.performance

CODECS = {
    "mp3": "libmp3lame",
    "aac": "aac",
    "opus": "libopus",
    "ogg": "vorbis",
    "flac": "flac",
    "alac": "alac",
    "wav": "pcm_s16le",
    "aiff": "pcm_s16be",
}
FORMATS = {"aac": "mp4", "alac": "mp4"}
RATES = [
    8000,
    11025,
    12000,
    16000,
    22050,
    24000,
    32000,
    44100,
    48000,
    64000,
    88200,
    96000,
    176400,
    192000,
    352800,
    384000,
]


def tune(rate, sec, seed):
    t = np.arange(round(rate * sec)) / rate

    def sin(f):
        return np.sin(2 * np.pi * f * t)

    f = 140 + 39 * np.sin(t * 4) + 3 * t
    a = np.maximum(0, np.sin(6 * np.pi * t)) ** 1.5
    x = np.c_[
        0.17 * sin(221 + 71 * t) + a * (0.23 * sin(f) + 0.1 * sin(f * 3)),
        0.19 * sin(777 + 35 * t) + a * (0.17 * sin(f)),
    ]
    rng = np.random.default_rng(seed)
    if seed % 7 == 0:
        x = x * 0.002
    if seed % 7 == 1:
        x = x * 1.95
    if seed % 7 == 2:
        x += rng.normal(0, 0.12, x.shape)
    if seed % 7 == 3:
        x[:, 1] = x[:, 0]
    if seed % 7 == 4:
        x = x[:, :1]
    if seed % 7 == 5:
        freq = 220 * 2 ** (rng.integers(0, 30, int(sec * 4) + 1) / 12)
        phase = np.cumsum(2 * np.pi / rate * freq[(t * 4).astype(int)])
        x[:] = (0.113 * (np.sin(phase) + 0.4 * np.sin(2 * phase)))[:, None]
    return x.astype("f")


def convert(x, r, k, b=128, cap=None):
    layout = "mono" if x.shape[1] == 1 else "stereo"
    buf = io.BytesIO()
    with av.open(buf, mode="w", format=FORMATS.get(k, k)) as dst:
        s = dst.add_stream(CODECS[k], rate=cap or r)
        s.layout = layout
        if k in ("mp3", "aac", "opus", "ogg"):
            s.bit_rate = b * 1000
        if k == "ogg":
            s.options = {"strict": "experimental"}
        f = av.AudioFrame.from_ndarray(np.ascontiguousarray(x.T), format="fltp", layout=layout)
        f.sample_rate = r
        f.pts = 0
        f.time_base = Fraction(1, r)
        for pkt in s.encode(f):
            dst.mux(pkt)
        for pkt in s.encode(None):
            dst.mux(pkt)
    buf.seek(0)
    with av.open(buf) as src:
        stream = src.streams.audio[0]
        rate = stream.rate
        res = av.AudioResampler(format="fltp", layout=layout, rate=rate)
        y = np.concatenate(
            [o.to_ndarray() for frame in src.decode(audio=0) for o in res.resample(frame)], axis=1
        ).T
    return y, rate


def check(x, y, r, s, k, b, cap=None):
    def level(z, rate):
        p = ChannelProof(z.shape[1], rate, min(r, s, cap or r))
        p.feed((np.clip(z.astype("d"), -1, 0.999999999) * 2**31).astype("<i4").tobytes())
        return p.finish()

    room = (
        LOSSLESS_ROOM
        if k in ("flac", "alac", "wav", "aiff")
        else POOR_ROOM
        if b <= 32 * x.shape[1]
        else AAC_ROOM
        if k == "aac"
        else LOSSY_ROOM
    )
    return level_fault(
        level(x, r),
        level(y, s),
        room,
        bits=16 if room == LOSSLESS_ROOM else None,
        codec="ogg_vorbis" if k == "ogg" else k,
    )


@pytest.mark.parametrize("part", [0, 1])
def test_matrix(part):

    from beatneat.domain.format_conversion import _AAC_RATES, _MP3_RATES, _OPUS_RATES

    cases = []
    for k, rates in [
        ("flac", RATES),
        ("wav", RATES),
        ("alac", RATES),
        ("aiff", RATES),
        ("aac", _AAC_RATES),
        ("mp3", _MP3_RATES),
        ("opus", _OPUS_RATES),
        ("ogg", [8000, 16000, 22050, 32000, 44100, 48000, 88200, 96000]),
    ]:
        for r in rates:
            for j in range(7 if k in ("flac", "wav", "alac", "aiff") else 42):
                b = (
                    (32, 48, 64, 96, 128, 192)[(j // 7) % 6]
                    if k not in ("wav", "flac", "alac", "aiff")
                    else 128
                )
                cap = r
                rate = 96000 if j >= 35 else r
                sec = (0.077, 0.377, 0.491, 1.05, 1.237, 1.291, 1.487)[(j + int(r // 1000)) % 7]
                if r >= 96000:
                    sec = min(sec, 0.55)
                if k == "ogg" and j % 7 == 4:
                    continue
                cases.append((k, rate, cap, j, b, sec))

    truncated = Counter()
    counts = Counter()
    invalid = Counter()
    refused = []
    for k, r, cap, j, b, sec in cases[part::2]:
        x = tune(r, sec, j)
        try:
            y, s = convert(x, r, k, b, cap)
        except av.error.FFmpegError as error:
            # A codec may not provide a given rate/bitrate pair in this build.
            invalid[k, type(error).__name__] += 1
            continue
        fault = check(x, y, r, s, k, b, cap)
        # Some native Vorbis builds lose a whole packet on very short clips.
        # An output missing more than 100 ms is damage, not a clean control.
        if len(y) / s < len(x) / r - 0.100:
            assert fault, (k, r, cap, j)
            truncated[k] += 1
            continue
        counts[k] += 1
        if fault:
            refused.append((k, r, cap, j, b, sec))
    print("Matrix", sum(counts.values()), counts, "Truncated", truncated, "Unavailable", invalid)
    assert set(counts) == set(CODECS)
    assert sum(counts.values()) >= 750, (counts, invalid)
    assert not refused, (len(refused), refused[:8])


def test_damage():
    for k in ("mp3", "aac", "opus", "ogg", "flac"):
        x = tune(48000, 5.113, 6)
        errors = []
        for fault in (
            "clean",
            "silent",
            "swap",
            "quieter",
            "gain",
            "gap",
            "click",
            "start",
            "end",
            "speed",
        ):
            z = x.copy()
            if fault == "silent":
                z[:, 1] = 0
            if fault == "swap":
                z = z[:, ::-1]
            if fault == "quieter":
                z *= 10**-0.05
            if fault == "gain":
                z *= 10**0.05
            if fault == "gap":
                z[96077:96557, 1] = 0
            if fault == "click":
                z[96077, 0] = 0.999
            if fault == "start":
                z = z[960:]
            if fault == "end":
                z = z[:-960]
            if fault == "speed":
                z = np.array(
                    [np.interp(np.arange(len(x)) * 1.001, np.arange(len(x)), u) for u in x.T],
                    dtype="f",
                ).T
            y, s = convert(z, 48000, k, 128)
            faulted = check(x, y, 48000, s, k, 128)
            if bool(faulted) != (fault != "clean"):
                errors.append(fault)
        assert not errors, (k, errors)


def test_filter():
    from beatneat.audio.loudness import INTERPOLATE, PEAK_CLOCK

    for rate in (48000, 96000, 192000):
        n = round(rate * 1.042)
        x = np.zeros(n, dtype="f")
        x[-330:-100] = 0.85 * np.sin(np.arange(230) * np.pi / 2 + 0.78539816)
        graph = av.filter.Graph()
        src = graph.add_abuffer(sample_rate=rate, format="fltp", layout="mono")
        last = src
        for spec in ["ebur128=metadata=1:framelog=verbose", *PEAK_CLOCK.split(","), INTERPOLATE]:
            name, args = spec.split("=", 1)
            node = graph.add(name, args)
            last.link_to(node)
            last = node
        sink = graph.add("abuffersink")
        last.link_to(sink)
        graph.configure()
        frame = av.AudioFrame.from_ndarray(x[None, :], format="fltp", layout="mono")
        frame.sample_rate = rate
        graph.push(frame)
        graph.push(None)
        frames = []
        while True:
            try:
                frames.append(graph.pull().to_ndarray())
            except av.error.EOFError:
                break
        y = np.concatenate(frames, axis=-1)
        assert y.size == (n + 9600) * 4
        assert np.max(np.abs(y)) > 0.84


def test_paired_speed():
    """Interleave the previous and current checks to share host load fairly."""
    import time

    from beatneat.audio import song_level

    wall = [0.0, 0.0]
    cpu = [0.0, 0.0]
    failures = [0, 0]
    for i in range(100):
        x = tune(48000, 2.31 + i * 0.001, i)
        k = ("mp3", "aac", "opus", "flac")[i % 4]
        for v in (0, 1) if i % 2 else (1, 0):
            start = time.perf_counter()
            clock = time.process_time()
            y, s = convert(x, 48000, k, 128)
            if v == 0:

                def old(z):
                    p = song_level.SongLevel(z.shape[1], 48000, 48000)
                    p.feed(
                        (np.clip(z.astype("d"), -1, 0.999999999) * 2**31).astype("<i4").tobytes()
                    )
                    return p.finish()

                room = LOSSLESS_ROOM if k == "flac" else AAC_ROOM if k == "aac" else LOSSY_ROOM
                fault = song_level.level_fault(
                    old(x), old(y), room, bits=16 if k == "flac" else None
                )
            else:
                fault = check(x, y, 48000, s, k, 128)
            failures[v] += bool(fault)
            cpu[v] += time.process_time() - clock
            wall[v] += time.perf_counter() - start
    assert not any(failures)
    print("Paired", wall, cpu, failures, wall[1] / wall[0])


@pytest.mark.parametrize(("layout", "channels"), [("5.0", 5), ("5.1", 6), ("6.1", 7), ("7.1", 8)])
def test_opus_speakers(layout, channels):
    from beatneat.audio.format_conversion_codec import _encoder_options
    from beatneat.domain.format_conversion import (
        ConversionOptions,
        ConversionSourceAudio,
        ConversionTarget,
        plan_conversion_audio,
    )

    plan = plan_conversion_audio(
        ConversionSourceAudio(48000, channels, 24, True, layout),
        ConversionOptions(ConversionTarget.OPUS, bitrate_kbps=256),
    )
    args = _encoder_options(plan)
    t = np.arange(48000) / 48000
    x = np.array(
        [
            0.17 * np.sin(2 * np.pi * t * (71 if i == 3 and channels >= 6 else 211 + 119 * i))
            for i in range(channels)
        ],
        dtype="f",
    )
    data = io.BytesIO()
    with av.open(data, mode="w", format="opus") as dst:
        stream = dst.add_stream("libopus", rate=48000)
        stream.layout = layout
        stream.bit_rate = 256000
        stream.options = {"mapping_family": args[args.index("-mapping_family") + 1]}
        frame = av.AudioFrame.from_ndarray(x, format="fltp", layout=layout)
        frame.sample_rate = 48000
        frame.pts = 0
        for packet in [*stream.encode(frame), *stream.encode(None)]:
            dst.mux(packet)
    data.seek(0)
    with av.open(data) as src:
        stream = src.streams.audio[0]
        assert stream.layout.name == layout
        res = av.AudioResampler(format="fltp", layout=layout, rate=48000)
        y = np.concatenate(
            [o.to_ndarray() for frame in src.decode(audio=0) for o in res.resample(frame)], axis=1
        )
    assert np.all(np.diag(np.corrcoef(x, y)[:channels, channels:]) > 0.8)
    assert not check(x.T, y.T, 48000, 48000, "opus", 256)
