The two Musepack fixtures contain a synthetic twelve-second 440 Hz sine wave.
Generate the WAV with FFmpeg.

```text
ffmpeg -f lavfi -i sine=frequency=440:sample_rate=44100:duration=12 -ac 2 -c:a pcm_s16le tone.wav
```

Encode it with the Musepack project Windows tools `mpcenc` 1.30.0 and `mppenc` 1.16.
[Musepack encoders](https://www.musepack.net/index.php?pg=win)

```text
mpcenc --silent tone.wav tone-sv8.mpc
mppenc --silent tone.wav tone-sv7.mpc
```

`tone-sv7-flush.mpc` is a 0.41-second stereo tone whose final samples require a synthesis flush
frame. Generate it as above with `duration=0.41`, then run `mppenc --silent` on the WAV.

`tone-hybrid.wv` and `tone-hybrid.wvc` are a 0.4-second stereo tone and its WavPack correction.
Generate the WAV as above with `duration=0.4` and `-fflags +bitexact`.
[WavPack 5.9.0 tools](https://www.wavpack.com/downloads.html)

```text
wavpack -b2.5 -c -m tone.wav tone-hybrid.wv
wvunpack -vm tone-hybrid.wv
```

The verified original and unpacked PCM MD5 is `26e1288f3d1b13e5d94c8d70b6003564`.
