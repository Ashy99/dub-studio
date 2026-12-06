# Dub Night Live local importer

**Add clip → Create playable map** installs a local library clip with character assignments and a corresponding MAKE project. This companion runs outside the game. A first-time host should open Dub Night Live and enter MAKE once to initialize the local profile.

## From a link to the booth

Paste the YouTube URL, choose the start and length if needed, and create the map. Studio prepares audio, timed lines and character tracks in the background. A matching local download can supply the media. Play from **Clips → My Library** by searching for **Dub Studio**. If the library was open during installation, switch to another tab and back. The game picks up the clip without a restart. Select **MAKE → Your Projects** for the editable version.

Select **Name unidentified tracks** during import to review voices with missing names. Play an excerpt, then choose an existing cast member or add a new one. Several detected fragments can share a character, including someone named in a local subtitle file. Saved drafts offer the same repair in the Mixer. The optional Codex naming step is under **Advanced tools** in Add clip. Players choose or receive their parts in the game.

## Character assignments and overlaps

Each game line points to one of up to eight cast members. Two characters can have different words over the same interval. A chorus assigned to several characters produces one timed line per member. A map requiring more than eight parts pauses at **Choose cast** so the host can combine tracks or leave selected parts on the original recording. Empty automatic review markers stay in Studio. When a local cast sheet already assigns every line, game import skips speaker detection. The installer saves confirmed cast choices locally and can recognize an identical labelled transcript on reimport.

Stem separation produces a backing track and a vocal guide. The importer uses the playable line intervals to mute original voices where the performers take over. With a shared vocal stem, an original voice that sings over a playable voice cannot always be isolated. Without a separated backing track, muting the original mix for playable intervals also removes the music in those intervals.

## Files written

The integration follows format version 1 observed in locally authored clip data for Windows Steam build 27161694. The two user-content directories are under `%APPDATA%\dub-night-live`. A future game build may change the format.

| Location | Purpose |
| --- | --- |
| `clips/dubstudio-…/clip.json` | Playable map, clip-relative millisecond timings and character IDs. Media and portraits sit alongside it. |
| `editor-projects/<uuid>/project.json` | Editable MAKE project, independent copies of its assets and a reference to the local clip. |

Studio stages the directories before adding them to the game. A repeated install of the same Studio project can reuse an intact version. Revised projects or occupied destinations receive separate folders. The importer writes no Workshop listing. The game's own sharing controls govern party distribution.

## Manual media handoff

The files export also produces `clip.mp4`, `lines.srt`, `character-map.txt`, the portable `cast.json` cue sheet, and, after successful separation, `backing.wav` and `vocals.wav`. In MAKE's **Split the Audio** screen, choose the WAVs under **Background Track** and **Vocals**. In **Clip Editor → Import**, use **Subtitles** for the SRT. **Line Translations** adds localized wording to lines. Use Studio's **Install playable map** command when you want the cast applied automatically.

## Reproduce the compatibility check

1. Open **Try Night Relay** in Studio. Select **Export → Install playable map**.
2. In **Clips → My Library**, search for *Night Relay*. The 14-second card shows two characters. On a solo host, selecting the card opens the booth with Mara's opening line.
3. Open the same clip in **MAKE**. The project shows six lines, split evenly between Mara and Kit. Kit enters at 2.75 seconds while Mara's first line continues until 4.65 seconds.
4. Compare the native view to the Studio timeline. Studio retains the alternate takes and exports an independently playable mixed MP4.

![Imported sample with the assigned cast, two audio tracks and simultaneous lines in MAKE](night-relay-in-game.jpg)
