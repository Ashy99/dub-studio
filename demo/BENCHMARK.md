# Automatic preparation of Night Relay

The example in the project picker ships with original stems, six authored lines and seven selectable takes. This benchmark exercises the same preparation worker used by **Add clip** on a separate copy of the 14-second MP4. The worker sees the compressed picture and mixed soundtrack. The harness gives it no captions, cast names, reference timings or stems. It reads the resulting project from disk.

## Results

| Input | Exact lyric lines on correct lane¹ | Overlap passages represented on two lanes² | What the editor opened |
| --- | ---: | ---: | --- |
| Stereo source | 6 of 6 | 3 of 3 | Two anonymous roles with three lines each. All six lines flagged for review. |
| Same clip folded to mono | 1 of 6 | 3 of 3 | Several incorrect lyrics, a merged line, and untitled review cues where the second voice could be heard. |

¹ Word order and words must match the authored line with one consistent mapping from anonymous lanes to performers. Ignore punctuation and case. Two role names still need to be set by the host.
² Two distinct lanes have cues that intersect inside the expected window. This score measures presence, including a blank review cue in the mono run. It does not establish exact boundaries or lyric recovery.

| Performer | Reference | Automatic stereo draft |
| --- | --- | --- |
| Mara | 1.000–4.650 | 0.983–4.360 |
| Kit | 2.750–4.400 | 2.671–4.140 |
| Mara | 5.000–8.750 | 5.120–8.320 |
| Kit | 6.500–9.400 | 6.383–9.020 |
| Kit | 9.750–12.000 | 9.980–11.793 |
| Mara | 10.750–13.250 | 10.771–12.700 |

In the final warm run the six stereo lines had a mean absolute start difference of **97 ms** and a mean absolute end difference of **353 ms** from the authored cue windows. These differences include the padding in the authored windows and do not measure a strictly aligned vocal onset.

## Timing and hardware

Windows 11 Pro build 26100, AMD Ryzen 5 5500 (6 cores / 12 threads), 15.8 GiB system RAM, CPU inference capped at four threads. Python 3.13.1, FFmpeg 8.0.1, sherpa-onnx 2.0.3, faster-whisper 1.2.1, CTranslate2 4.9.2, English small model, int8. Source SHA-256 is `b3c6c4cc82471c6e0268c8c9f19659e72d1d753385a13cbedcf229ddad18392f`.

The clock runs from local import through clipping, separation, transcription, speaker detection, waveform calculation and saving the project. It excludes downloading a clip, opening the editor, listening review and any in-game import. Runs launch a new Python process.

| Model cache and input | Wall time |
| --- | ---: |
| Empty model cache, stereo, including model downloads over the network | 183.24 s |
| Warm, stereo, after the model download and other benchmark activity finished | 14.57 s |
| Warm, stereo, during concurrent build and model download | 21.72 s and 40.45 s |
| Warm, mono, during the same workload | 21.69 s |

The empty-cache timing was captured during implementation, immediately before an adjustment that extended a short overlap tail on its existing performer lane. Its word output was the same. Network speed dominates that first run. The measurements above were collected on 6 December 2026.

This sample has two intelligible performers panned to stable, different stereo positions. Solo passages let the worker estimate each voice's left/right gain and measure how much each projection suppresses the other singer. When those checks pass, the worker transcribes both projections. When the input lacks sufficient evidence, as in the mono control, the worker transcribes the vocal mix and marks detected overlaps for listening review. These are observations on one original fixture. Dense harmonies, moving voices and same-position duets need their own measurements.

## Reproduce

From the source checkout with dependencies and FFmpeg installed:

```powershell
.\.venv\Scripts\python.exe demo\benchmark.py
.\.venv\Scripts\python.exe demo\benchmark.py --mono
.\.venv\Scripts\python.exe demo\benchmark.py --fresh-model-cache
```

The fresh-cache run downloads new weights into a temporary directory. Other runs reuse the machine's model cache. The harness writes projects outside the user's library and removes its scratch directory on exit.
