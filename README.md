# Dub Studio

Turn a YouTube clip into a playable Dub Night Live map on Windows.

[Browse playable maps made with Dub Studio on the Steam Workshop](https://steamcommunity.com/workshop/browse/?appid=5099290&browsesort=textsearch&section=readytouseitems&p=1&num_per_page=30&days=7&searchtext=%22dub+studio%22).

For a 2-minute video, it takes about 15 minutes on average to go from a YouTube link to a playable map, including time to review the subtitles and make minor corrections.

1. Download the [latest Windows ZIP](https://github.com/Ashy99/dub-studio/releases/latest/download/DubStudio-Windows-x64.zip), extract the whole folder, and open `DubStudio.exe`.
2. Choose **Add clip**, paste the YouTube link and enter roughly how many people speak, or leave it on **Auto**. For videos over 2:30, choose the section to dub.
   To use the video’s own words and timing, tick **Use YouTube captions**. Studio tries creator captions first, then automatic captions. If neither has lines for your clip, Studio transcribes it locally.
   For local transcription, keep **Fast** or choose **More accurate (slower)**. Studio asks before downloading Whisper Medium (about 1.5 GB). Caption imports fall back to **Fast** if Medium isn’t installed.

   <img src="docs/screenshots/add-clip.png" width="440" alt="Add a clip with YouTube captions enabled, eight speakers, speaker marking and uncertain line review.">

3. Choose **Create playable map**. If you enabled **Mark speakers on video**, box each character during two short lines where they speak alone. In the *Night Relay* demo below, Mara is the voice at the larger radio dish. Save each example, then choose **Create playable map** to continue.

   <img src="docs/screenshots/mark-speakers.png" width="520" alt="Mara’s radio dish is boxed in the video. Her second solo example runs from 5.10 to 6.40 seconds and is ready to save.">

4. With **Review uncertain lines** enabled, click a dotted caption and choose **Preview line** to hear it. Edit the words or pick the right **Character** for that line. Check quick handoffs and shared vocals by ear. To name a whole voice track, click its name.
5. Choose **Finish & install** when review is complete. If you chose **Prepare for Studio only**, use **Export → Install playable map** when ready. In Dub Night Live, open **Clips → My Library** and search for **Dub Studio**.

   <img src="docs/screenshots/review-timeline.png" width="860" alt="Night Relay’s review timeline with a flagged caption selected, the character and caption controls, and the Finish &amp; install button.">

Open **Library** to revisit your saved dubs. **Activity → Clear completed** clears finished jobs and keeps the dubs in your library.

In the timeline, press **C** and click a caption to cut it. **V** returns to selection. **Alt-drag** a caption or a selection to copy it to another time or voice track. Right-click a caption and choose **Harmonise caption** to give several voices the same line or record multiple parts on one track.

Drag with **Range** and choose **Caption range** to transcribe just that section, or **Trim** to keep the section as a new project.
