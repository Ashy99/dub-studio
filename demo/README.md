# Night Relay

Night Relay is a 14-second original duet. Mara and Kit operate two radio dishes across a valley. The backing track combines a seven-bar synth arrangement, bass, kick, snare and hats at 120 BPM. Both vocal parts use synthesized performances so the sample can ship without recordings of real people.

## Try it

Open **Night Relay** from the editor. Play from **2.75 s**. Mara continues her opening line while Kit comes in. Solo each lane in turn, then play them together. Mara's first cue includes a second, softer take. Changing the selected take leaves Kit's entrance in place.

The camera shows an original animated observatory. The title fades as the satellite passes the dishes. The source video contains the full original guide mix. The separate accompaniment and guide files let the editor mute the original voices when playing the recorded takes.

## Timing reference

| Performer | Start (s) | End (s) | Line |
| --- | ---: | ---: | --- |
| Mara | 1.00 | 4.65 | Send a little light across the valley. |
| Kit | 2.75 | 4.40 | I see it now. |
| Mara | 5.00 | 8.75 | Hold that signal till the morning. |
| Kit | 6.50 | 9.40 | I can hear you coming through. |
| Kit | 9.75 | 12.00 | Ringing in the wires. |
| Mara | 10.75 | 13.25 | Carry us home. |

The expected overlaps are **2.75–4.40 s**, **6.50–8.75 s**, and **10.75–12.00 s**. The supplied project contains these authored timings and the original stems. To evaluate automated preparation, import `clip.mp4` as a new local clip without supplying captions. Compare the resulting cues to this table and count missing or misassigned lines separately from timing adjustments.

## Rebuild the sample

From this directory on Windows, run the following with a Python installation that includes NumPy and Pillow, the Windows desktop English speech voices, and an FFmpeg build with libx264:

```powershell
python generate.py --ffmpeg "C:\tools\ffmpeg.exe"
```

The generator overwrites this sample's media and project JSON. Line IDs, typography placement, musical notes, animation and drawing are deterministic. The exact synthesized voices depend on installed English speech voices and the Windows version. FFmpeg version can also affect the encoded bytes.

`generate.py` draws the scene and animates it frame by frame using Pillow. It synthesizes the accompaniment with NumPy, applies melodic pitch envelopes to the original speech, and writes the stems and takes as 24 kHz PCM WAV. `make-voices.ps1` renders the original lines using Windows speech synthesis. The film uses rasterized Bahnschrift and Consolas text from the build machine. No font files are included here.
