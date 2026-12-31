# Checking the sound after conversion

The comparison in `audio/channel_proof.py` uses the original unfiltered decode, the
requested gain and the finished decode. An exact PCM reference remains an additional
requirement for transformed lossless PCM. The source and stage must still pass the
ordinary decode, format, checksum and fingerprint checks that apply to their recipe.

| Check | Decision | Basis |
|---|---|---|
| Speakers | Preserve named positions and count. Only standard mono and stereo can use an implied output label. | A matching count can conceal a change from back to side speakers. Opus surround uses mapping family 1. |
| Time | One offset for all channels. Search up to 2 ms either way, plus 1,024 samples for AAC priming when both length and correlation support it. | Container timestamps normally remove codec delay. Repeated realignment would hide drift. |
| Length | Two output frames for lossless conversions. Allow 9 ms for lossy timing, up to one extra 1,024-sample packet plus 1 ms for AAC and Vorbis within the outer duration check. | Rounding when resampling, encoder padding and 20 ms trim controls. |
| Waveform | Compare signed averages at 4 kHz per speaker. For active passages longer than 200 ms require correlation of at least 0.30 at ordinary rates. | Swaps and a 0.1% speed change decorrelate the test songs. Low rates, bass-only channels and downsampling can discard source content. |
| Gain | Above 0.95 correlation, allow power ratios 0.83 to 1.20, with a 1.11 upper bound for MP3. Allow down to 0.70 after reducing the rate. | A 1 dB error changes power by a factor of 1.26. The MP3 control lost about 0.45 dB. Loud AAC and low bit rates need more room. |
| Gaps | Measure every 2 ms. Look for three near-silent windows or four consecutive windows under 10% of expected power with sharp edges. | A 10 ms dropout covers at least four whole windows. Vorbis can smooth its edges or make a gradual dip on its own. |
| Clicks and noise | Check sample jumps against the surrounding five windows. A jump above 0.16 and four times the nearby maximum plus 0.07, or 12 windows above 1.7 times that maximum plus 0.025, warrants a hold. Check peak spikes separately. | Single-sample impulses can lose height in AAC. Sustained extra noise raises sample differences even when the song stays at the same level. |
| Very quiet or low-rate audio | The lossy power floor is −70 dB. Up to 32 kbps per speaker, use stricter evidence for dropouts and omit the small-gain and click tests. | Lossy encoders may remove quiet parts or combine channels. Subtle faults can pass. |

`tests/performance/test_v0910_conversion_matrix.py` exercises the comparison in memory
using the locked PyAV and NumPy extras. The controls use changing notes, chirps, quiet
and loud passages, noisy tracks, mono and duplicated stereo, short clips and rate changes.
A codec that cannot create a file contributes no successful trial. The test counts only
complete encodes with decodable output. It also checks synthetic damage and the peak
filter at 48, 96 and 192 kHz. These trials isolate the sound comparison. Short clips
may still lack enough fingerprint evidence for a real lossy conversion.
